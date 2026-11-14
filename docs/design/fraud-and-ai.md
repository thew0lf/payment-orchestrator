# Fraud monitoring and AI

Status: built in `services/risk-scoring` (scoring, velocity, detectors), `services/assistant` and
`services/data-jobs`; ticket status in backlog Epics J, K and L
Related: ADR 13, ADR 14, `services/risk-scoring/python`, PP-01 Section 08

Fraud is handled in four layers that run at different speeds. Machine learning and large language
models help in every layer, but they have different jobs: a model **scores**, rules **decide**, and
a language model **explains, investigates and drafts**. No language model ever approves, declines
or moves money on its own.

```
 milliseconds            seconds to minutes          hours                  days
+-----------------+     +--------------------+     +-----------------+    +-------------------+
| 1. Decide       | --> | 2. Watch           | --> | 3. Investigate  | -> | 4. Learn          |
| per payment     |     | the event stream   |     | cases           |    | labels, retrain   |
| risk service    |     | streaming detectors|     | console + agent |    | PySpark + LightGBM|
+-----------------+     +--------------------+     +-----------------+    +-------------------+
```

## 1. Decide: every payment, before authorization

Built today: `services/risk-scoring/python` answers `Score` for the core before routing.

| Step | What | Status |
|---|---|---|
| Rules | Blocklists, velocity, BIN country against IP and billing country, amount bands; shadow rules record without acting | Built |
| Model | LightGBM, versioned with metadata, kill switch to rules only | Built |
| Decision | approve, review, step up (3DS challenge) or decline, with reasons | Built |
| Real-time velocity | Counters in Redis per card fingerprint, email hash, device, IP and BIN over 1 minute, 1 hour and 24 hours | J1 |
| Network signals | 3DS result, AVS and CVV results, network token presence, wallet device data as features | J2 |
| Explanations | Top feature contributions (SHAP) returned with every score, shown in the console | J3 |

The latency budget is 30 ms at p99. If the risk service is down the core follows the tenant's
policy (fail open under an amount, fail closed above it), and that choice is logged on the payment.

Card data never reaches the risk service. Features use the vault's keyed fingerprint, BIN, brand
and country.

## 2. Watch: patterns no single payment shows

Streaming detectors consume the Kafka event stream, so they see every payment, attempt, refund,
payout and dispute across a tenant. Each detector is a rule in the shared rule shape (ADR 5); when
it fires it emits `rule.fired`, which reaches alert groups and can apply an effect.

| Pattern | Signal | Effect |
|---|---|---|
| Card testing | Bursts of small authorizations with high decline rates per merchant account, BIN range, IP or device | Raise step-up for the cohort; rate limit; alert |
| Enumeration | Many distinct cards from one device or customer; sequential card numbers in a BIN | Block the device or customer for a window |
| Account takeover | New device plus changed email or address, then a high-value charge | Hold for review |
| Refund abuse | Refunds exceeding captures for a customer, or refunds to a different instrument | Require two people for further refunds |
| Payout fraud | New payee or changed bank account followed by a large payout | Cooling-off hold; account verification before release |
| Merchant account health | Dispute and fraud ratios per account against card network monitoring programs | Alert at early warning; shift routing weight; never split volume to hide a ratio |
| Model drift | Score distribution or approval rate per cohort moving outside its band | Alert the model owner; fall back to rules if severe |

Detectors start in shadow, like every rule, and are promoted by two people.

## 3. Investigate: cases with an assistant

Reviews and alerts become **cases** in the console: the payment or cluster, its signals, the score
and its explanation, related payments by fingerprint, device and email, and the tenant's notes.

The fraud assistant (Epic K) works the case alongside the analyst:

- **Summarizes** what happened, in order, citing the records it read.
- **Explains** the score in plain words from the SHAP contributions.
- **Finds related activity** by calling the platform's search tools (same card fingerprint, device,
  email hash, BIN range) and proposes linking cases.
- **Answers questions** like "Is this a card testing run?" with retrieval over the platform's own
  playbooks, network rules and past resolved cases (RAG).
- **Drafts** dispute evidence against the network reason code, and customer communications.

The analyst decides. A suggested block, refund or rule change is a proposal the analyst approves,
and the decision is recorded as a label for layer 4.

## 4. Learn: labels and retraining

| Source | Label |
|---|---|
| Chargebacks with fraud reason codes | Fraud |
| Network fraud reports | Fraud |
| Analyst decisions on cases | Fraud or legitimate |
| Approved payments with no dispute after the dispute window | Legitimate |

PySpark jobs (Epic L) build training sets from the event archive with point-in-time correct
features, so a model never learns from information it would not have had at decision time.
A new model ships as a **challenger** in shadow beside the champion, is compared on the same
traffic, and is promoted through the same two-person change as a rule. Every score records the
model version that produced it.

## The AI assistant: architecture and boundaries

| Part | Choice |
|---|---|
| Models | Amazon Bedrock, in the primary region, with model invocation logging to the audit archive |
| Orchestration | A Python `assistant` service; tool calls against the platform's public API |
| Tools | Read tools by default (payments, attempts, routing history, health, cases, search); write tools return proposals |
| Authorization | The assistant acts with the signed-in user's permission codes and scope; it can never see more than the user |
| Retrieval | Hybrid search (keyword and vector) over playbooks, network rule summaries, decline code references, ADRs and resolved cases; reranking; answers cite sources; filtered by tenant |
| Store | pgvector in Aurora, or a Bedrock knowledge base, per tenant partition |
| Guardrails | Bedrock Guardrails for PII and denied topics; tool layer strips anything card-like before it reaches a model |
| Prompts | Versioned as data, reviewed like routing configs, each with golden cases |
| Evaluation | Retrieval and answer evals run in CI on a fixed set; a prompt or model change that regresses fails the build |
| Audit | Every turn records user, prompt version, model, tools called and records read |

What the assistant may never do: approve or decline a payment, move money, change a rule, a weight
or a credential without a person approving the proposal, or receive card numbers, CVV or bank
account numbers.

## Operations copilot

The same assistant, with the operations tool set, answers the questions operators ask during an
incident: "Why did approvals drop on ma_atlas_1 since 9am?" (approval window, decline codes by
processor, circuit state, recent config versions), "Which accounts are near their monthly cap?",
"What changed in routing yesterday?". Proposals such as "shift 20 percent of weight from
ma_atlas_1 to ma_beacon_1 for two hours" become a config version a person approves.

## Data jobs (PySpark)

| Job | Input | Output |
|---|---|---|
| Training sets | Event archive, labels | Point-in-time feature tables for the risk model |
| Feature backfill | Event archive | Historical velocity and aggregate features |
| Settlement reconciliation | Processor settlement files, ledger | Matched, unmatched and amount-mismatch reports; ledger adjustments proposed |
| Dispute and fraud ratios | Disputes, captures | Ratios per tenant and merchant account for monitoring and routing |

Jobs run on EMR Serverless or Glue, defined in Terraform with the same control tags, reading from
the S3 archive and writing to S3 and BigQuery.

## Compliance notes

- No card data enters the risk service, the assistant, the vector store or any model prompt.
- Model and prompt changes are changes: versioned, reviewed by two people, logged.
- Decisions that affect a customer (decline, hold) keep their reasons, so a tenant can answer
  "why was I declined" and an assessor can see how the decision was made.
- Bedrock runs inside the platform's AWS account and region; prompts and outputs are not used to
  train provider models. HIPAA tenants use only HIPAA-eligible services under their BAA.
