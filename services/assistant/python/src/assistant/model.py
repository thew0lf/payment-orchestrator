"""Model access through the Bedrock Converse API, with a scripted model for tests and evals."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol


@dataclass
class Reply:
    stop_reason: str  # end_turn, tool_use, guardrail_intervened, max_tokens
    content: list[dict[str, Any]]  # Converse content blocks: {"text"} or {"toolUse"}
    model_id: str


class Model(Protocol):
    model_id: str

    def converse(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Reply: ...


class BedrockModel:
    """Converse with tool use and a guardrail. Invocation logging is configured on the account
    (infra/terraform/modules/aws-bedrock), so every prompt and response lands in the audit archive."""

    def __init__(self, model_id: str, guardrail_id: str | None, guardrail_version: str = "DRAFT", region: str | None = None, client: Any = None, max_tokens: int = 2000):
        import boto3

        self.model_id = model_id
        self.guardrail = {"guardrailIdentifier": guardrail_id, "guardrailVersion": guardrail_version, "trace": "enabled"} if guardrail_id else None
        self.client = client or boto3.client("bedrock-runtime", region_name=region)
        self.max_tokens = max_tokens

    def converse(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Reply:
        req: dict[str, Any] = {
            "modelId": self.model_id,
            "system": [{"text": system}],
            "messages": messages,
            "inferenceConfig": {"maxTokens": self.max_tokens, "temperature": 0},
        }
        if tools:
            req["toolConfig"] = {"tools": tools}
        if self.guardrail:
            req["guardrailConfig"] = self.guardrail
        out = self.client.converse(**req)
        return Reply(out["stopReason"], out["output"]["message"]["content"], self.model_id)


class ScriptedModel:
    """Plays back a fixed sequence of replies and records what it was shown, for tests and evals."""

    model_id = "scripted"

    def __init__(self, replies: list[list[dict[str, Any]]]):
        self.replies = list(replies)
        self.seen: list[dict[str, Any]] = []

    def converse(self, system: str, messages: list[dict[str, Any]], tools: list[dict[str, Any]]) -> Reply:
        self.seen.append({"system": system, "messages": [m for m in messages], "tools": [t["toolSpec"]["name"] for t in tools]})
        content = self.replies.pop(0)
        return Reply("tool_use" if any("toolUse" in c for c in content) else "end_turn", content, self.model_id)
