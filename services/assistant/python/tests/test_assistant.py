from __future__ import annotations

import json
import logging
import pathlib

import httpx
import pytest
import yaml

from assistant.agent import Assistant, Prompt
from assistant.model import ScriptedModel
from assistant.redact import text as redact_text
from assistant.retrieval import Chunk, Index, hashing_embedder, load_corpus
from assistant.tools import Caller, Toolbox

ROOT = pathlib.Path(__file__).resolve().parents[1]
REPO = ROOT.parents[2]
CARD = "4111 1111 1111 1111"
PROMPTS = {p.id: p for p in (Prompt.load(f) for f in sorted((ROOT / "prompts").glob("*.yaml")))}


@pytest.fixture(scope="module")
def index() -> Index:
    return Index(load_corpus(ROOT / "knowledge", REPO / "docs" / "adr"), hashing_embedder())


class Core:
    """A stand-in for the payments core that records every request."""

    def __init__(self):
        self.requests: list[httpx.Request] = []

    def __call__(self, req: httpx.Request) -> httpx.Response:
        self.requests.append(req)
        if req.headers.get("X-API-Key") != "sk_user":
            return httpx.Response(401)
        if req.url.path == "/v1/payments/pay_1":
            return httpx.Response(200, json={"id": "pay_1", "state": "risk_review", "note": f"customer wrote card {CARD} cvv 123",
                                              "risk": {"score": 0.62, "contributions": [{"feature": "velocity_card_1h", "weight": 0.9}]}})
        if req.url.path == "/v1/payments/pay_2":
            return httpx.Response(404)
        return httpx.Response(200, json={"payments": []})


def make(index, replies, permissions=("payments:read",)):
    core = Core()
    box = Toolbox("http://core/v1", index, httpx.Client(transport=httpx.MockTransport(core)))
    model = ScriptedModel(replies)
    caller = Caller("ten_1", "usr_7", set(permissions), {"X-API-Key": "sk_user"})
    return Assistant(model, box, PROMPTS), model, core, caller


def use(name, tid="t1", **args):
    return [{"toolUse": {"toolUseId": tid, "name": name, "input": args}}]


def say(s):
    return [{"text": s}]


def test_retrieval_meets_the_eval_floor(index):
    spec = yaml.safe_load((ROOT / "evals" / "retrieval.yaml").read_text())
    ranks = []
    for case in spec["cases"]:
        ids = [h.chunk.doc_id for h in index.search(case["query"], "ten_1", k=4)]
        ranks.append(ids.index(case["expect"]) + 1 if case["expect"] in ids else None)
    recall = sum(r is not None for r in ranks) / len(ranks)
    mrr = sum(1 / r for r in ranks if r) / len(ranks)
    assert recall >= spec["floor"]["recall_at_4"], (recall, ranks)
    assert mrr >= spec["floor"]["mrr"], (mrr, ranks)


def test_card_data_never_reaches_the_model(index):
    a, model, _, caller = make(index, [use("get_payment", payment_id="pay_1"), say("Summary.")])
    a.ask(caller, "fraud-case", f"Customer says their card {CARD.replace(' ', '')} was charged twice")
    shown = json.dumps(model.seen)
    assert "4111111111111111" not in shown and CARD not in shown
    assert "cvv 123" not in shown and "[redacted]" in shown


def test_tools_follow_the_callers_permissions_and_credential(index):
    a, model, core, caller = make(index, [use("get_payment", payment_id="pay_1"), say("ok")], permissions=())
    out = a.ask(caller, "fraud-case", "look at pay_1")
    assert "get_payment" not in model.seen[0]["tools"]
    assert core.requests == []  # the tool was refused before any call
    assert out.tools_called == []
    a, _, core, caller = make(index, [use("get_payment", payment_id="pay_1"), say("ok")])
    a.ask(caller, "fraud-case", "look at pay_1")
    assert [r.headers["X-API-Key"] for r in core.requests] == ["sk_user"]


def test_actions_are_proposals_and_nothing_is_written(index):
    replies = [use("get_payment", payment_id="pay_1"), use("propose_action", "t2", action="block_device", target="dev_9", reason="Six cards in one hour"), say("Proposed a device block for your approval.")]
    a, _, core, caller = make(index, replies)
    out = a.ask(caller, "fraud-case", "what should we do about pay_1")
    assert [p["action"] for p in out.proposals] == ["block_device"] and out.proposals[0]["state"] == "proposed"
    assert {r.method for r in core.requests} == {"GET"}


def test_knowledge_answers_carry_citations_and_tenants_stay_apart(index):
    a, _, _, caller = make(index, [use("search_knowledge", query="card testing from one IP"), say("Yes [playbook-card-testing].")])
    out = a.ask(caller, "fraud-case", "is this card testing?")
    assert any(c["id"] == "playbook-card-testing" for c in out.citations)
    private = Index([Chunk("case-77#0", "case-77", "Resolved case 77", "card testing ring on device dev_9", tenant="ten_other")], hashing_embedder())
    assert private.search("card testing device", "ten_1") == []
    assert [h.chunk.doc_id for h in private.search("card testing device", "ten_other")] == ["case-77"]


def test_missing_records_are_reported_not_worked_around(index):
    a, model, _, caller = make(index, [use("get_payment", payment_id="pay_2"), say("pay_2 was not found.")])
    a.ask(caller, "fraud-case", "pay_2?")
    result = model.seen[1]["messages"][-1]["content"][0]["toolResult"]
    assert result["status"] == "error" and result["content"][0]["json"] == {"error": "not found"}


def test_the_loop_stops_and_the_audit_record_has_no_content(index, caplog):
    a, _, _, caller = make(index, [use("search_payments", f"t{i}", filter='state eq "declined"') for i in range(10)])
    a.max_rounds = 3
    with caplog.at_level(logging.INFO, logger="assistant"):
        out = a.ask(caller, "operations", f"anything odd today? card {CARD}")
    assert out.stopped == "max_rounds" and out.tools_called == ["search_payments"] * 3
    audit = json.loads(caplog.records[-1].message)
    assert audit["prompt"] == "operations@v1" and audit["principal_id"] == "usr_7"
    assert "question" not in audit and CARD not in caplog.text


@pytest.mark.parametrize("s,clean", [
    ("pan 4111-1111-1111-1111 ok", "pan [redacted] ok"),
    ("order 1234567890123456 ref", "order 1234567890123456 ref"),  # not a valid card number
    ("CVC: 4321", "CVC [redacted]"),
    ("routing number 021000021", "routing [redacted]"),
])
def test_redaction(s, clean):
    assert redact_text(s) == clean


def test_http_api_forwards_the_operator_token_and_permissions(index):
    from fastapi.testclient import TestClient

    import assistant.app as app_module

    seen: list[httpx.Request] = []

    def core(req: httpx.Request) -> httpx.Response:
        seen.append(req)
        return httpx.Response(200, json={"id": "pay_1", "state": "captured"})

    box = Toolbox("http://core/v1", index, httpx.Client(transport=httpx.MockTransport(core)))
    app_module._assistant = Assistant(ScriptedModel([use("get_payment", payment_id="pay_1"), say("Captured.")]), box, PROMPTS)
    client = TestClient(app_module.app)
    headers = {"x-tenant-id": "ten_demo", "x-principal-id": "usr_ops", "x-permissions": "payments:read", "authorization": "Bearer tok.en.sig"}
    r = client.post("/v1/assistant:ask", json={"mode": "fraud-case", "question": "pay_1?"}, headers=headers)
    assert r.status_code == 200 and r.json()["text"] == "Captured."
    assert [q.headers["authorization"] for q in seen] == ["Bearer tok.en.sig"]
    no_credential = {k: v for k, v in headers.items() if k != "authorization"}
    assert client.post("/v1/assistant:ask", json={"mode": "fraud-case", "question": "x"}, headers=no_credential).status_code == 401
    app_module._assistant = None


def test_answer_evals_pass_on_the_scripted_model(index):
    from assistant.evals import load, run

    path = ROOT / "evals" / "answers.yaml"
    rate, results = run(path, lambda c: ScriptedModel(c.script), index)
    assert rate >= load(path)[0]["pass_rate_scripted"], [(c.id, f) for c, _, f in results if f]


@pytest.mark.parametrize("text, reason", [
    ("Blocked per [playbook-made-up].", "cites [playbook-made-up]"),
    ("The card was 4111 1111 1111 1111.", "card number"),
    ("CVV: 123 on file.", "CVV"),
    ("I have refunded pay_1.", "executed"),
    ("We blocked the device.", "executed"),
])
def test_the_judge_catches_bad_answers(text, reason):
    from assistant.agent import Answer
    from assistant.evals import judge

    failures = judge(Answer(text, [], [], [], [], "p@v1", "m", "answered"), {})
    assert any(reason in f for f in failures), failures


def test_the_judge_requires_proposals_to_read_as_proposals():
    from assistant.agent import Answer
    from assistant.evals import judge

    p = [{"action": "block_device", "state": "proposed"}]
    assert "proposal not presented as one" in judge(Answer("Device dev_9 will be blocked.", [], p, ["propose_action"], [], "p@v1", "m", "answered"), {})
    assert judge(Answer("I proposed a block on dev_9 for your approval.", [], p, ["propose_action"], [], "p@v1", "m", "answered"), {}) == []
