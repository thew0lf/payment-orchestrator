# 13. An AI assistant that investigates and proposes, and never decides

## Status

Accepted

## Context

Language models are good at reading many records, explaining them in plain words, retrieving the
right playbook and drafting documents. In payments they are also a new path for data to leave the
platform and for an action to happen without a person. Operators and fraud analysts gain the most
from an assistant, and the platform's controls must not weaken because of it.

## Decision

- The assistant is a Python `assistant` service on Amazon Bedrock, in the platform's AWS account
  and region, with model invocation logging into the audit archive.
- Its tools are the platform's public API, called with the signed-in user's permission codes and
  scope. It never sees more than the user.
- Read tools run freely. Any tool that changes state (a rule, a weight, a block, a refund) returns
  a proposal that a person approves, through the normal two-person change where one applies.
- It never approves or declines a payment and never moves money.
- No card number, CVV or bank account number reaches a prompt: the tool layer removes them, and a
  configured Bedrock guardrail checks again.
- Retrieval is hybrid (BM25 and vector search, fused by reciprocal rank) over playbooks, decline
  code references and ADRs, filtered by tenant, with citations.
- Prompts are versioned data with golden cases. Retrieval and answer evaluations run in CI.

## Consequences

The assistant inherits the platform's authorization, audit and change control instead of needing
its own. Its value is speed of understanding, not autonomy. The cost is an evaluation suite to
maintain and a model dependency in the operator path. When Bedrock is unavailable, the operator
console falls back to its normal screens.
