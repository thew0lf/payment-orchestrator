# Delivery plan and backlog

Status: Active
Owner: Architecture
Related: `../architecture/process.md`, `../design/wireframes.md`, `../adr/`, PP-01 Section 14

The platform is decomposed into epics of vertically sliced tickets, each with acceptance criteria.
Sequencing puts the riskiest assumption first: that one charge holds together across five languages,
including a decline cascade and a processor answer that never arrives.

Status legend: `DONE` in this repository, `IN PROGRESS`, `TODO`.

## Milestones

- **M1 Contracts and decisions**: PP-01, the contracts, ADRs, the control matrix.
- **M2 Walking skeleton**: every service running natively, one charge end to end through the core.
- **M3 Money paths**: ACH, payouts, refunds, disputes, settlement and reconciliation.
- **M4 Production posture**: infrastructure, controls, observability, assessments.
- **M5 Swappable core**: the Go and TypeScript cores pass the same suite.

## Epic A: Contracts

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| A1 | Public API on the AIP profile | DONE | Generated from `build.py`; Redocly lint clean; list, search, filter, field policy, `requestId`, `If-Match`, RFC 9457 problems on every resource |
| A2 | Service Protobufs | DONE | `buf lint` clean; `buf breaking` against main in CI |
| A3 | Event envelope and schemas | DONE | Every example validates against its schema in CI |
| A4 | Go bindings committed and checked | DONE | Regeneration in CI produces no diff |
| A5 | `x-required-permissions` per operation | DONE | Generated for every operation by `contracts/openapi/build.py`; the core packages the document and its guard enforces those codes for every public route (a route matching no operation is 404); a test checks that every core route is a documented operation, that the guard returns the documented code for refund, capture and payee reads, and that a refund without `payments:refund` is 403 |
| A6 | `RuleFilter` tree replaces flat routing conditions | DONE | `contracts/rules/filter.schema.json` with shared fixtures; evaluators in the router (Go) and risk rules (Python) pass them and refuse invalid trees when rules load; routing rules use the tree; the OpenAPI `RuleFilter` is built from the same schema |

## Epic B: Edge services (Go)

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| B1 | Connector gateway with processor simulator | DONE | Three processors, three raw dialects normalized into one taxonomy; idempotency; GetStatus ledger; lost-answer scenario; signed webhooks; race-tested |
| B2 | Router | DONE | Rules, eligibility, caps per currency with alerts, approval-aware weights, continuity, sticky, last-decline avoidance, acquirer-aware cascade, failover pool, circuit breaker per tenant; outcome id and cap increments in one atomic script |
| B3 | Webhook ingester | DONE | Adapter verification; claim, publish, then confirm, so nothing is acknowledged before it is published; publish keyed by transaction; Kafka over TLS with SCRAM |
| B4 | First real processor adapter | TODO | Passes the same conformance suite as the simulator against the processor's sandbox |
| B5 | Connector conformance suite | DONE | `internal/conformance` in the connector gateway: an adapter supplies its service, two merchant accounts, its sandbox's outcome amounts, a webhook signer and a way to slow its calls; the suite checks the lifecycle, idempotency, canonical declines, a lost answer and a timeout resolved by GetStatus without a second transaction, account isolation, and signed, fresh, duplicate and out-of-order webhooks; all three simulator profiles pass it |
| B6 | Routing configs from the configuration store | TODO | Versioned configs in MongoDB, edited in the console; the file remains for local runs |

## Epic C: Payments core (Kotlin)

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| C1 | Payment state machine and API | DONE | Every transition in PP-01 Section 05; states, actions, API, `If-Match`; integration tests; a property test over 30 seeded random sequences of capture, void, refund and request replays, checking state, ledger balance, receivable, refund events and replay status after every step |
| C2 | `requestId` receipts | DONE | Replay returns the stored response with `Idempotency-Replayed`; 422 on a different body; 409 while in flight |
| C3 | Double-entry ledger with outbox | DONE | Lines balance per currency in every transaction; event exists if and only if the commit did |
| C4 | Temporal payment workflow | DONE | `PaymentWorkflow`: assess, then one activity per hop, cascading on advice; a timer in the workflow voids an authorization not captured in time; activities are the same steps as the in-request charge and safe to repeat, so a worker killed mid-hop never authorizes twice (the payment becomes unknown for the reconciler); tests on the Temporal test server with time skipping |
| C5 | Reconciler for `unknown` | DONE | Resolves through GetStatus; never re-charges; ledger entry on resolution |
| C6 | Core drives the slice | DONE | `smoke.sh` charges, replays, cascades, captures, refunds and checks the ledger through the core's public API (the lost-answer and webhook scenarios still call the edge directly; the reconciler path is covered by the core's tests) |
| C7 | Operator tokens in the core | DONE | The console signs two-minute ES256 tokens (operator, tenant, role); the core verifies issuer, audience, signature, expiry and lifetime, and maps the role to permissions from its own table; a JWKS issuer entry admits an identity provider; the console runs live against the core |
| C8 | Card facts for routing | DONE | The vault's `DescribeToken` (connector gateway only) returns brand, BIN, last four, issuing country and funding from a BIN table, and fingerprint; the gateway's `DescribePaymentMethod` relays them; the core stores them with the payment method and sends them to risk and the router, which apply brand filters, international caps and sticky sessions |

## Epic D: Risk and vault

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| D1 | Risk rules with shadow mode and a versioned model | DONE | Kill switch; shadow rules record without acting; thresholds tested |
| D2 | Token vault with envelope encryption | DONE | Per-card data key, versioned KEK with older versions readable, Forward to allow-listed hosts, caller allow lists |
| D3 | Vault KEK in KMS | DONE | `VAULT_KMS_KEY_ID` wraps each data key with KMS, the token as encryption context; `aws-pci-zone` creates the KEK, whose policy allows Encrypt and Decrypt to the vault's Pod Identity role only, with that context, and no grants; records wrapped by environment keys still open while those keys are configured; environment keys remain for laptops and tests |
| D4 | Risk features from the event stream | DONE | The core emits `payment.created` with card facts in the outbox; `risk_scoring.velocity_stream` records each one in the velocity windows under the keys scoring uses, by payment id, so a payment counts once whether it was scored first or streamed first; scoring adds its own payment to the same windows |
| D5 | Vault store on PostgreSQL | DONE | `PgStore` behind `VAULT_DATABASE_URL`, with TLS when `VAULT_DATABASE_CA` is set (the image carries the RDS CA bundle and the Helm values point at it); `aws-pci-zone` creates the vault's Aurora in the PCI subnets under the PCI zone key, requiring TLS and reachable only from those subnets; the vault runs two replicas; tests run against PostgreSQL in CI; the in-memory store remains for laptops and tests |
| D6 | KEK re-wrap job | DONE | `token-vault rewrap` re-wraps data keys under the current KEK version (the KMS key when set, which moves environment-key records to KMS) in batches; each update is guarded by the exact wrapped key it read, so a card changed meanwhile is left alone and the job resumes from any stop; progress per batch, records per version, and `VAULT_KEK` versions with no records left in its report |

## Epic E: ACH, payouts and settlement

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| E1 | Banking calendar service | DONE | `calendar.v1` in the payout gateway: Federal Reserve holidays as rules for any year, Saturday and Sunday observance included; cutoffs per rail that a provider can only tighten; settlement, clearing and arrival dates; ACH return windows by SEC code |
| E2 | Payees and remittance | DONE | Individuals paid as PPD without addenda; businesses as CCD, CCD+ (one RMR segment in one 80-character record) or CTX (X12 820 in up to 9,999 records); lines must net to the payout and carry no delimiters; checked before a payout joins a batch |
| E3 | Payout batches | DONE | Batched per tenant, provider, rail and cutoff from the calendar; release submits each payout with the key batch/payout so a second release pays nothing twice; a late batch rolls to the next window and payees are told; settlement and per-payout returns |
| E4 | ACH debits and returns | DONE | Return codes normalized; R01 and R09 presented again at most twice within 180 days of settlement; unauthorized, stop and account returns block the method; notifications of change record the fields the next entry must use |
| E5 | Payout persistence and API | DONE | PostgreSQL store for payees, destinations, payouts and batches with an outbox and publisher; internal `payouts.v1` API; public payee and payout endpoints in the core with `requestId` receipts; scheduled release at each cutoff that finishes interrupted releases; `payout.v1` adapter over gRPC with a Go provider simulator, where a definite refusal fails only its payout |

## Epic F: Operator console

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| F1 | BFF with allow list and session | DONE | Unlisted route is 404 signed in or not; role permissions enforced; cookie is httpOnly, SameSite strict, Secure in production and carries no token; personas and demo data refused in production unless `DEMO=true`; core timeouts answer 504 and the client keeps its `requestId` |
| F2 | Payments, detail and actions | DONE | Capture, void, refund with `requestId` and `If-Match`; 409 and 412 handled; Playwright journeys |
| F3 | Merchant accounts, routing, payouts, webhooks | DONE | Rendered from the API profile; filters validated server side |
| F4 | OIDC sign-in | DONE | Authorization code with PKCE (S256), state and nonce in a signed ten-minute cookie; the ID token is verified against the provider's JWKS (RS256 or ES256), issuer, audience, expiry and nonce; role and tenant from configured claims; persona sign-in refused whenever `OIDC_ISSUER` is set; tests against a stand-in provider |
| F5 | Rules, integrations and alerts screens | DONE | Rules: list with lifecycle and shadow results, builder on the shared condition tree (its evaluator passes `contracts/rules/fixtures.yaml`), preview sentence, simulator, two-person promotion; Integrations: processors with merchant accounts, health and credential rotation; Alerts: groups, channels and `rule.fired` events; a `rules` resource in the OpenAPI document; the demo backend serves all three |

## Epic G: Infrastructure and controls

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| G1 | Control matrix and tags | DONE | Every control maps to PCI DSS, SOC 2, ISO 27001 and HIPAA; policy tests fail on an unimplemented control |
| G2 | AWS primary and GCP edge in Terraform | DONE | Checkov clean with reasoned skips; validate in CI |
| G3 | Hardened Helm chart per service | DONE | Non-root, read-only, default-deny NetworkPolicy; `check.py` verifies flows; Checkov on rendered manifests |
| G4 | Native local stack | DONE | `process-compose up` with no containers; smoke test passes |
| G5 | Observability | IN PROGRESS | RPC metrics on every Go service; OpenTelemetry traces across languages |
| G6 | Image signing and SBOM | DONE | Pull requests touching deploy, services, apps or contracts build each image and upload an SPDX SBOM; on main each image is pushed to GHCR by digest, checked to run as non-root, signed keylessly with Cosign under the deploy workflow's identity, its SBOM attached as a signed attestation, and the signature verified in the job; a Kyverno policy admits pods in `payorch`, and ephemeral containers added to them, only with images from that registry, by digest, signed by that workflow and carrying the SBOM attestation, tested offline in CI for the registry and digest rule |
| G7 | Secrets as mounted files | DONE | The chart mounts each `secretFiles` Secret read-only at `/run/secrets/<secret>/<KEY>`; Go, Kotlin (configtree), Python, Rust and the console read those files under `SECRETS_DIR`, with the environment taking precedence; the Checkov skip for CKV_K8S_35 is removed |
| G8 | Service mesh with mTLS | DONE | Istio sidecars with the CNI plugin and mesh-wide STRICT mTLS (`deploy/mesh`, ADR 15); the chart renders an AuthorizationPolicy per service from `ingressFrom`; the vault takes the caller from the SPIFFE ID in `x-forwarded-client-cert`, accepting only one element issued to it; an admission policy keeps every pod in `payorch` in the mesh; the deploy workflow copies the sidecar image by a pinned digest and signs it; every workload carries the `encryption_in_transit` label |
| G9 | Security groups for pods in the CDE | DONE | The VPC CNI add-on enables pod ENIs in standard mode and NetworkPolicy enforcement; the cluster role has AmazonEKSVPCResourceController; the chart requires `securityGroupIds` in the CDE and renders a SecurityGroupPolicy; the `aws-pci-zone` groups admit the connector on 50063 from the app tier and the vault on 50061 from the connector only, with probes, metrics, DNS and istiod flows and the vault's Aurora |

## Epic H: Documentation

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| H1 | PP-01 Technical Architecture | DONE | Reviewed independently |
| H2 | ADRs | DONE | Fifteen decisions with context and consequences |
| H3 | PP-02 to PP-06 and the portfolio PDF | IN PROGRESS | Rendered from the house style; PP-06 generated from the matrix |
| H4 | README, getting started, configuration | IN PROGRESS | A new engineer runs the stack from the README alone |

## Epic I: Swappable core

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| I1 | Go core | TODO | Passes the core suite; selected by one deploy setting |
| I2 | TypeScript core | TODO | Passes the core suite; selected by one deploy setting |
| I3 | Matrix on the README | TODO | Suite results per core on every commit |

## Epic J: Fraud monitoring

See `../design/fraud-and-ai.md` and ADR 14.

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| J1 | Real-time velocity features | DONE | Redis counters per card fingerprint (1 minute, 1 hour), email hash (24 hours), IP hash (1 hour), device (24 hours) and BIN (1 minute, 1 hour); scoring p99 under 100 ms in the test suite |
| J2 | Network signals as features | DONE | `ScoreRequest.network` carries the 3DS outcome and ECI, AVS and CVV results, network token and wallet; the core stores each authorization's AVS and CVV letters with their time on the payment method and sends them on the method's later payments for `NETWORK_CHECKS_MAX_AGE` (30 days); eight model features (model risk-2026.12.1, which lists the 3DS and wallet inputs no caller sends); rules `three-ds-rejected` and `cvv-no-match-last-authorization` (shadow); `payment.created` carries the raw signals and the PySpark training set builds the same features; tenant signals never replace the service's own facts |
| J3 | Score explanations | DONE | Top contributions returned with every score and shown on the payment |
| J4 | Streaming detectors | DONE | Card testing, enumeration, refund abuse and payout to a new destination as shadow-first detectors on the event stream, emitting `rule.fired` (`risk_scoring.detectors`) |
| J4b | Account takeover detector | DONE | `customer.session_started` and `customer.profile_changed` events in the catalog; a shadow detector fires when a customer with a known device starts a session from a new one, changes contact details within a day of that session, and within a day of that change creates a payment at or above the configured amount |
| J5 | Dispute and fraud ratio monitoring | DONE | Monthly dispute count and fraud amount ratios per merchant account against configured early-warning and excessive thresholds (`rules/ratio-thresholds.yaml`); a `merchant_account.chargeback_ratio` event per account; a `routing.weight_proposed` event per breaching account and routing config that weights it; each proposal halves (early warning) or removes (excessive) the account's weight and gives it to healthy accounts in the same config; two approvals required; a breaching account never gains weight |
| J6 | Case management | DONE | A payment held for review opens a review case (also written by the reconciler's sweep when a run stopped first); a live `rule.fired` event on `CASES_TOPIC` opens an alert case, one per event in a tenant, and a payment subject must belong to that tenant; `risk_scoring.detectors` writes its fires in the outbox envelope with stable event ids; `GET /cases`, `GET /cases/{id}` and `POST /cases/{id}:decide` with `cases:read` and `cases:write`; approve routes the payment (a release workflow under Temporal, with the authorization expiry timer), decline declines it, and a decision whose payment did not move is applied again by a repeat or by the sweep; each decision on a payment is a `good` or `fraud` label sent once to ReportLabel under a claim and retried until accepted, and the risk service records a label once per idempotency key; `case.decided` event; Cases screen in the console for the risk role (ops reads) |
| J7 | Champion and challenger models | DONE | `models/registry.yaml` names the champion and a challenger; the challenger scores every payment in shadow and each pair of scores and bands is logged as `risk.challenger`; `risk_scoring.registry` sets the challenger, requests, approves and cancels a promotion under a file lock, refusing approval by the requesting name, with every step in `models/promotions.jsonl`; names are not authenticated, so the registry is a reviewed commit shipped read-only in the image; a running service rereads a writable registry on change and keeps its models if it fails to load; drift is the PSI of the last 2000 champion scores against the training score distribution kept in the model metadata, checked every 500 scores, and a `risk.drift` log event at PSI 0.2 or more raises the `risk-model-drift` CloudWatch alarm on the security topic, which CloudWatch and EventBridge may publish to and whose key they may use |

## Epic K: AI assistant on Bedrock

See ADR 13.

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| K1 | Assistant service and tool layer | DONE | `services/assistant`: Python on the Bedrock Converse API; read tools call the core with the caller's credential; tools filtered by the caller's permission codes; actions are proposals |
| K2 | Data boundary | DONE | Card numbers (Luhn), CVV and bank account data removed from questions and tool results; Bedrock Guardrail blocks them again; a test proves a card number never reaches the model |
| K3 | Hybrid retrieval | DONE | BM25 and vector search fused by reciprocal rank, optional reranker, tenant filtered, cited by document id; playbooks, decline code reference and ADRs |
| K4 | Fraud case assistant | DONE | Panel on the payment page: summary, score explanation from the drivers, related activity and evidence drafts through the fraud-case prompt and tools; proposals shown for approval |
| K5 | Operations copilot | DONE | Panel on the overview: approval, cap and routing questions answered from live records through the operations prompt; changes come back as proposals |
| K6 | Prompt versions and evaluations | DONE | Prompts as versioned data; retrieval evals in CI with a recall@4 and MRR floor; answer evals (`evals/answers.yaml`) through the full turn loop against fixture records, graded by a rule judge (required tools, citations retrieved in the turn, actions as proposals, no card, CVV or account numbers, no claims of execution); CI runs them on the scripted model; `ASSISTANT_EVAL_MODEL` runs them against a Bedrock model with its own floor |
| K7 | Terraform for Bedrock | DONE | `aws-bedrock`: guardrail and version, invocation logging to an encrypted log group, a pod role that may converse only through the guardrail, Pod Identity; the bedrock-runtime VPC endpoint is in `aws-network` |

## Epic L: Data jobs (PySpark)

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| L1 | Point-in-time training sets | DONE | Features as of decision time only, labels as of the cutoff, matured payments only; a test proves later events change nothing (`services/data-jobs`) |
| L2 | Settlement reconciliation | DONE | Settlement files matched to the ledger by processor transaction; matched, amount mismatch and missing on either side; fee and difference adjustments proposed for approval |
| L3 | Ratio and feature backfills | DONE | Monthly dispute and fraud ratios per merchant account; velocity feature backfill (`payorch-job velocity`) with every online velocity window per payment, point in time, partitioned by date, for any date range |
| L4 | EMR Serverless in Terraform | DONE | `aws-data-jobs`: lake bucket, EMR Serverless on `emr-spark-8.0.0` in the data subnets, least-privilege job role, KMS-encrypted logs, control tags; CI runs the jobs on synthetic archives |

## Epic M: Logging and SIEM

See `../design/logging-and-siem.md`.

| ID | Ticket | Status | Acceptance criteria |
|---|---|---|---|
| M0 | Security control failure detection | DONE | EventBridge alerts the security topic when CloudTrail, Config, GuardDuty, Security Hub, flow logs or firewall logging are stopped, deleted or changed (PCI 10.7.2) |
| M1 | Service logs shipped from every pod | DONE | Fluent Bit DaemonSet values and Terraform: services and audit log groups (KMS, 365 days), write-only shipping role through Pod Identity; core logs as JSON |
| M2 | Redaction at the edge | DONE | Lua filter replaces Luhn-valid card numbers and card or bank fields; CI runs it in LuaJIT and proves a card number never passes |
| M3 | Security Lake and SIEM | DONE | Security Lake (OCSF) for CloudTrail, S3 data, VPC flow, Security Hub, EKS audit, WAF and Route 53 in both regions; OpenSearch domain in the data subnets (VPC only, KMS, TLS 1.2, IAM fine-grained access, audit logs, three zones and dedicated masters); seven Sigma detections with replay tests, installed into Security Analytics by `infra/detections/load.py` |
| M4 | Platform audit records in the SIEM | DONE | `core.audit` per API request including failed authentication, start and stop of auditing; `console.audit` per sign-in, sign-out and proxied call; `vault.audit` per vault call; all top-level JSON lines routed to the audit log group |
| M5 | Review and incident records | DONE | `/v1/security/reviews` records one review per reviewer and day and lists the days without one; `/v1/security/incidents` keeps a timeline of findings, actions, evidence (S3 URI with SHA-256) and state changes, closes only with evidence; the database keeps reviews and entries append-only; operators with `security:review` only |

