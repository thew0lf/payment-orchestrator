"""HTTP API: POST /v1/assistant:ask. The console BFF forwards the operator's credential and
permission codes; the assistant calls the core with that same credential."""
from __future__ import annotations

import logging
import os
import pathlib
from dataclasses import asdict
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, Field

from . import secret_files
from .agent import Assistant, Prompt
from .model import BedrockModel
from .retrieval import Index, hashing_embedder, load_corpus
from .tools import Caller, Toolbox

ROOT = pathlib.Path(__file__).resolve().parents[2]
REPO = ROOT.parents[2] if len(ROOT.parents) > 2 else ROOT


class Ask(BaseModel):
    mode: Literal["fraud-case", "operations"]
    question: str = Field(min_length=1, max_length=4000)


def bedrock_embedder(model_id: str, region: str | None):
    import json

    import boto3

    client = boto3.client("bedrock-runtime", region_name=region)

    def embed(texts: list[str]) -> list[list[float]]:
        out = []
        for t in texts:
            r = client.invoke_model(modelId=model_id, body=json.dumps({"inputText": t[:8000], "normalize": True}))
            out.append(json.loads(r["body"].read())["embedding"])
        return out

    return embed


def build(env: dict[str, str] | None = None) -> Assistant:
    if env is None:
        secret_files.load()
    env = dict(os.environ if env is None else env)
    region = env.get("AWS_REGION")
    embed = bedrock_embedder(env["EMBEDDING_MODEL_ID"], region) if env.get("EMBEDDING_MODEL_ID") else hashing_embedder()
    adr = pathlib.Path(env.get("ASSISTANT_ADR_DIR", REPO / "docs" / "adr"))
    index = Index(load_corpus(ROOT / "knowledge", adr), embed)
    model = BedrockModel(env["ASSISTANT_MODEL_ID"], env.get("GUARDRAIL_ID"), env.get("GUARDRAIL_VERSION", "DRAFT"), region)
    prompts = {p.id: p for p in (Prompt.load(f) for f in sorted((ROOT / "prompts").glob("*.yaml")))}
    return Assistant(model, Toolbox(env.get("CORE_BASE_URL", "http://payments-core:8080/v1"), index), prompts)


app = FastAPI(title="payorch assistant")
logging.basicConfig(level=logging.INFO, format="%(message)s")
_assistant: Assistant | None = None


@app.get("/healthz")
def healthz() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/v1/assistant:ask")
def ask(body: Ask, x_tenant_id: str = Header(), x_principal_id: str = Header(), x_permissions: str = Header(default=""),
        x_api_key: str | None = Header(default=None), authorization: str | None = Header(default=None)):
    global _assistant
    if not (x_api_key or authorization):
        raise HTTPException(401, "a caller credential is required")
    _assistant = _assistant or build()
    headers = {"X-API-Key": x_api_key} if x_api_key else {"Authorization": authorization or ""}
    caller = Caller(x_tenant_id, x_principal_id, {p for p in x_permissions.split() if p}, headers)
    return asdict(_assistant.ask(caller, body.mode, body.question))
