# Fraud monitoring and AI

Status: built in `services/risk-scoring` (scoring, velocity, detectors), `services/assistant` and
`services/data-jobs`
Related: ADR 13, ADR 14, `services/risk-scoring/python`, PP-01 Section 08, backlog Epics J, K and L

Fraud is handled in four layers that run at different speeds. Machine learning models and large
language models help in every layer, with different jobs: a model **scores**, rules **decide**, and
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

`services/risk-scoring/python` answers `Score` for the payments core before routing.

| Step | What | Status |
|---|---|---|
| Rules | Email hash blocklist; card, email, IP, device and BIN velocity; issuing country against billing country; first charges over $500; prepaid cards on trials; 3DS rejection; CVV mismatch (shadow). Shadow rules record matches without acting | Built |
| Model | LightGBM, versioned with metadata; a kill switch falls back to rules only | Built |
| Decision | approve, review, step up (3DS challenge) or decline, with reasons | Built |
| Real-time velocity | Redis sorted-set windows per tenant: card fingerprint (1 minute, 1 hour), email hash (24 hours), IP hash (1 hour), device (24 hours), BIN (1 minute, 1 hour) | Built |
| Network signals | 3DS result, AVS and CVV results, network token and wallet as model features; the payments core sends AVS, CVV and network token | Built |
| Explanations | Top five LightGBM feature contributions (log-odds) returned with every model score, shown on the payment | Built |

The payments core calls `Score` with a 300 ms deadline, and the test suite holds scoring under
100 ms at p99. If the risk service is unavailable, the payments core fails open below `RISK_FAIL_OPEN_BELOW_MINOR`
(default 5000 minor units) and declines with `risk_unavailable` at or above it, recording
`fail_open` or `fail_closed` on the payment.

The payments core sends card facts, customer id, amount, attempt kind, and the AVS, CVV and
network token signals. It sets no email hash, IP address, device fingerprint or billing country, so rules on
those facts do not match payments the core scores.

Card data never reaches the risk service. Features use the vault's keyed fingerprint, BIN, issuing
country and funding.

## 2. Watch: patterns no single payment shows

`risk_scoring.detectors` reads event envelopes as JSON lines and emits `rule.fired` envelopes, with
effects marked `applied: false` in shadow. Detectors are configured in `rules/detectors.yaml`, and
every detector is `mode: shadow` there. A live `rule.fired` on `CASES_TOPIC` opens an alert case in the payments
core.

| Pattern | Signal | Effect |
|---|---|---|
| Card testing | Bursts of small authorizations with high decline rates per merchant account or BIN | Raise step-up for the cohort; rate limit; alert |
| Enumeration | More than 5 distinct cards from one device or customer in an hour | Block the device or customer for a window |
| Account takeover | New device plus changed email or address, then a charge of at least 50,000 minor units within a day | Require step-up, hold the payment, alert |
| Refund abuse | Refunds exceeding captures for a customer | Require two people for further refunds; alert |
| Payout fraud | New bank account or card destination followed within 72 hours by a payout of at least 100,000 minor units | Hold the payout; verify the destination; alert |
| Merchant account health | Dispute ratio per merchant account over 30 days against an early-warning ratio below card network program thresholds | Alert; reduce routing weight |

Model drift is checked inside the risk service, not by a detector: the population stability index
(PSI) of the last 2000 champion scores against the training distribution, checked every 500 scores.
At PSI 0.2 or more, a `risk.drift` event raises the `risk-model-drift` alarm on the security topic.
A person sets the kill switch (`RISK_MODEL_ENABLED=false`).

## 3. Investigate: cases with an assistant

Payments held for review and live detector fires become **cases** in the operator console (`GET /cases`,
`POST /cases/{id}:decide`), with the subject, the reasons and the risk assessment.

The fraud assistant works the case alongside the analyst:

- **Summarizes** what happened, in order, citing the records it read.
- **Explains** the score in plain words from the LightGBM feature contributions.
- **Finds related activity** with `search_payments`; against the payments core the filter is
  `state eq "<state>"` only.
- **Answers questions** like "Is this a card testing run?" with retrieval over the platform's own
  playbooks, decline code reference and ADRs (RAG).
- **Drafts** dispute evidence against the network reason code, and customer communications.

The analyst decides. The assistant executes nothing: a suggested block, refund or rule change is
returned as a proposal and listed in the assistant panel. The analyst's decision on a case
(`POST /cases/{id}:decide`) is sent to the risk service as a label.

## 4. Learn: labels and retraining

| Source | Label |
|---|---|
| A `LABEL_CHARGEBACK_FRAUD` or `LABEL_FRAUD_REPORT` label received by the cutoff | Fraud |
| Analyst decisions on cases, sent as `LABEL_FRAUD_REPORT` or `LABEL_GOOD` | Fraud or legitimate |
| Every other payment created at least 120 days (`--maturity-days`) before the cutoff | Legitimate |

Case decisions are the only caller of `ReportLabel` in the code.

PySpark jobs build training sets from the event archive with point-in-time correct
features, so a model never learns from information it would not have had at decision time.
A new model runs as a **challenger** in shadow beside the champion (`models/registry.yaml`), scored
on the same payments and logged as `risk.challenger`. Promotion is a request and an approval under
two different names through `risk_scoring.registry`. Every score records the model version that
produced it.

## The AI assistant: architecture and boundaries

| Part | Choice |
|---|---|
| Models | Amazon Bedrock, in the primary region, with model invocation logging to a KMS-encrypted CloudWatch log group |
| Orchestration | A Python `assistant` service; tool calls against the platform's public API |
| Tools | Read tools: payment, payment attempts, payment refunds, payment search and knowledge search, each gated by a permission code; `propose_action` records proposals |
| Authorization | The assistant acts with the signed-in user's permission codes and scope; it can never see more than the user |
| Retrieval | Hybrid search (BM25 and vector, reciprocal rank fusion) over playbooks, the decline code reference and ADRs; optional reranker; answers cite document ids; filtered by tenant |
| Store | In-memory index built at startup; embeddings from Bedrock (`EMBEDDING_MODEL_ID`) or a local hashing embedder |
| Guardrails | A Bedrock guardrail (`GUARDRAIL_ID`, provisioned by `aws-bedrock`) for PII and denied topics; the tool layer strips anything card-like before it reaches a model |
| Prompts | Versioned as data, reviewed like routing configs, each with golden cases |
| Evaluation | Retrieval and answer evals run in CI on a fixed set; a prompt or model change that regresses fails the build |
| Audit | Every turn records user, prompt version, model, tools called and records read |

The assistant never:

- approves or declines a payment or moves money;
- changes a rule, a weight or a credential without a person approving the proposal;
- receives card numbers, CVV or bank account numbers.

## Operations copilot

The same assistant, with the operations tool set, answers the questions operators ask during an
incident:

- "Why did approvals drop on `ma_atlas_1` since 9am?" (approval window, decline codes by processor,
  circuit state, recent config versions)
- "Which accounts are near their monthly cap?"
- "What changed in routing yesterday?"

Proposals such as "shift 20 percent of weight from `ma_atlas_1` to `ma_beacon_1` for two hours" are
listed for a person; the assistant changes nothing.

## Data jobs (PySpark)

| Job | Input | Output |
|---|---|---|
| Training sets | Event archive, labels | Point-in-time feature tables for the risk model |
| Feature backfill | Event archive | Historical velocity and aggregate features |
| Settlement reconciliation | Processor settlement files, ledger | Matched, unmatched and amount-mismatch reports; ledger adjustments proposed |
| Dispute and fraud ratios | Authorizations, disputes, fraud labels | Ratios per tenant and merchant account for monitoring and routing |

Jobs run on EMR Serverless (`aws-data-jobs`, `emr-spark-8.0.0`, data subnets) with the control tags,
reading the S3 archive and writing Parquet to S3.

## Compliance notes

- No card data enters the risk service, the assistant, the in-memory knowledge index or any model prompt.
- Model and prompt changes go through change control: versioned, reviewed by two people and logged.
- Decisions that affect a customer (decline, hold) keep their reasons, so a tenant can answer
  "why was I declined" and an assessor can see how the decision was made.
- Bedrock runs inside the platform's AWS account and region; prompts and outputs are not used to
  train provider models. HIPAA tenants use only HIPAA-eligible services under their BAA.
