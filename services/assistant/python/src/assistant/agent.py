"""The turn loop: system prompt from a versioned file, tool calls until an answer, an audit record
per turn. The loop stops after a fixed number of tool rounds; the answer then says so."""
from __future__ import annotations

import json
import logging
import pathlib
import time
from dataclasses import asdict, dataclass
from typing import Any

import yaml

from . import redact
from .model import Model
from .tools import Caller, Session, ToolError, Toolbox

log = logging.getLogger("assistant")


@dataclass
class Prompt:
    id: str
    version: int
    system: str

    @classmethod
    def load(cls, path: pathlib.Path) -> "Prompt":
        d = yaml.safe_load(path.read_text())
        return cls(d["id"], d["version"], d["system"])

    @property
    def ref(self) -> str:
        return f"{self.id}@v{self.version}"


@dataclass
class Answer:
    text: str
    citations: list[dict[str, str]]
    proposals: list[dict[str, Any]]
    tools_called: list[str]
    records_read: list[str]
    prompt: str
    model: str
    stopped: str


class Assistant:
    def __init__(self, model: Model, toolbox: Toolbox, prompts: dict[str, Prompt], max_rounds: int = 6):
        self.model = model
        self.toolbox = toolbox
        self.prompts = prompts
        self.max_rounds = max_rounds

    def ask(self, caller: Caller, mode: str, question: str, history: list[dict[str, Any]] | None = None) -> Answer:
        prompt = self.prompts[mode]
        session = Session(caller)
        tools = [t.spec() for t in self.toolbox.available(caller)]
        messages = list(history or []) + [{"role": "user", "content": [{"text": redact.text(question)}]}]
        started, stopped, text = time.time(), "max_rounds", ""
        for _ in range(self.max_rounds):
            reply = self.model.converse(prompt.system, messages, tools)
            messages.append({"role": "assistant", "content": reply.content})
            if reply.stop_reason == "guardrail_intervened":
                stopped, text = "guardrail", "This request was blocked by the content guardrail."
                break
            uses = [c["toolUse"] for c in reply.content if "toolUse" in c]
            if not uses:
                stopped, text = "answered", "\n".join(c["text"] for c in reply.content if "text" in c)
                break
            results = []
            for u in uses:
                try:
                    out, status = self.toolbox.call(session, u["name"], u.get("input") or {}), "success"
                except ToolError as e:
                    out, status = {"error": str(e)}, "error"
                results.append({"toolResult": {"toolUseId": u["toolUseId"], "content": [{"json": out if isinstance(out, dict) else {"results": out}}], "status": status}})
            messages.append({"role": "user", "content": results})
        if stopped == "max_rounds":
            text = "I stopped after the maximum number of tool calls without a complete answer. The records read are listed below."
        answer = Answer(text, session.citations, [asdict(p) for p in session.proposals], session.calls, session.records_read, prompt.ref, self.model.model_id, stopped)
        # The audit record: who asked, with which prompt and model, what was read and proposed. No content.
        log.info(json.dumps({
            "event": "assistant.turn", "tenant_id": caller.tenant_id, "principal_id": caller.principal_id, "mode": mode,
            "prompt": prompt.ref, "model": self.model.model_id, "tools": session.calls, "records_read": session.records_read,
            "proposals": [p.id for p in session.proposals], "stopped": stopped, "ms": int((time.time() - started) * 1000),
        }))
        return answer
