# Configuration and security

Every service is configured by environment variables.

## Secrets

Secrets are never in the repository.

- **Locally** they come from `deploy/local/.env` and `deploy/local/.env.vault` (generated, git ignored).
- **In Kubernetes** they come from Secrets that External Secrets syncs from AWS Secrets Manager.
  Values files name those Secrets and never hold secret values. Each Secret is mounted read-only at
  `/run/secrets/<secret>/<KEY>`.

At startup each service reads the files under `SECRETS_DIR` (default `/run/secrets`), each as the
setting named by the file. A variable already set in the environment takes precedence. A file that
exists but cannot be read stops startup.

| Services | How they load the files |
|---|---|
| Go, Python and operator console | Every file whose name matches `[A-Z][A-Z0-9_]*` |
| Payments core and payout gateway | Through Spring's configtree, as properties named by the key |
| Token vault | Only the settings it uses |

Each service reads the files once at startup, so a rotated Secret takes effect after a pod restart.
Secret values never appear in the pod environment.

## Services

### Connector gateway (Go)

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `50063` | gRPC and Connect listen port |
| `SIM_WEBHOOK_KEY` | required | Hex, at least 32 bytes; derives each credential's webhook signing secret |
| `SIM_LATENCY_SCALE` | `1` | Multiplies each simulated processor's latency; `0` in tests |
| `PAYOUT_SIM_PROVIDER_ID` | `prov_sim` | Provider id of the `payout.v1` simulator served on the same port |
| `VAULT_URL` | empty | The token vault, for example `http://token-vault:50061`; `DescribePaymentMethod` reads card facts from it as `connector-gateway`. Empty answers `DescribePaymentMethod` with `FAILED_PRECONDITION`, and the payments core then stores a payment method without card facts |

### Router (Go)

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `50062` | gRPC and Connect listen port |
| `ROUTING_CONFIG` | `config/routing.yaml` | Tenants, merchant accounts, versioned configs and rules; validated at start, reloaded on `SIGHUP` |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Caps, sticky sessions, last declines, approval windows, circuits |

The routing file's `health` block sets the circuit breaker (`circuitFailures`, `circuitCooldown`)
and cap alert thresholds (default 50, 70, 80 and 90 percent).

### Webhook ingester (Go)

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `8081` | HTTP port; `POST /v1/webhooks/{processor}/{endpoint}` |
| `CONNECTOR_URL` | `http://127.0.0.1:50063` | Where verification happens |
| `WEBHOOK_CREDENTIALS` | empty | `processor/endpoint=credential_ref` pairs; unknown endpoints are 404 |
| `REDIS_URL` | `redis://127.0.0.1:6379/0` | Event id claims (two minutes) and deduplication (30 days) |
| `KAFKA_BROKERS`, `KAFKA_TOPIC` | empty, `processor.webhooks.v1` | When set, publish to Kafka with all-replica acknowledgement |
| `KAFKA_TLS`, `KAFKA_USERNAME`, `KAFKA_PASSWORD` | `true`, empty, empty | TLS to the brokers, and SCRAM-SHA-512 when a username is set (MSK on 9096) |
| `EVENTS_FILE` | `webhook-events.jsonl` | Local stand-in when no brokers are set |

### Token vault (Rust)

| Variable | Meaning |
|---|---|
| `VAULT_ADDR` | Listen address, default `0.0.0.0:50061` |
| `VAULT_KMS_KEY_ID` | KMS key ARN or alias of the KEK (`aws-pci-zone` module output `vault_kek_alias`); when set, each data key is wrapped by KMS with the token as encryption context, using the pod's role. Empty: `VAULT_KEK` wraps |
| `VAULT_KEK` | `version:base64key` list, 32-byte keys, last is current. Locally a generated key. Required without `VAULT_KMS_KEY_ID`; with it, opens records wrapped by these keys before the move to KMS |
| `VAULT_FINGERPRINT_KEY` | Base64 key for card fingerprints, so the same card matches across tokens without decryption |
| `VAULT_TOKENIZE_CALLERS`, `VAULT_FORWARD_CALLERS`, `VAULT_DETOKENIZE_CALLERS`, `VAULT_MANAGE_CALLERS`, `VAULT_DESCRIBE_CALLERS` | Comma lists of caller ids (service account names) allowed per operation; Detokenize is empty by default; DescribeToken defaults to `connector-gateway` |
| `VAULT_CALLER_SOURCE` | `mesh` (default): the caller is the service account in the SPIFFE ID of the mesh client certificate, read from `x-forwarded-client-cert`, which must hold exactly one element whose `By` is the vault's own identity; `header`: the `x-caller-id` header, for a laptop without the mesh (`deploy/local` sets it), refused when `VAULT_KMS_KEY_ID` or `VAULT_DATABASE_URL` is set |
| `VAULT_TRUST_DOMAIN`, `VAULT_CALLER_NAMESPACE`, `VAULT_SERVICE_ACCOUNT` | Trust domain and namespace of the vault and its callers, and the vault's own service account; default `cluster.local`, `payorch` and `token-vault`. Any other identity is `anonymous` |
| `VAULT_DATABASE_URL` | PostgreSQL URL of the vault's own database (Aurora in the PCI subnets); empty keeps records in process memory |
| `VAULT_DATABASE_CA` | Path of a PEM CA bundle; when set, database connections use TLS and trust only it |
| `VAULT_DATABASE_POOL` | Connections in the pool, default 8 |
| `VAULT_REWRAP_BATCH` | Records per batch for `token-vault rewrap`, default 500 |
| `VAULT_BIN_TABLE` | Path of a CSV of `prefix,country,funding` rows; the longest matching prefix gives a card's issuing country and funding. Empty: those facts are empty |
| `VAULT_FORWARD_HOSTS` | `processor=host1\|host2;processor2=host` allow list for Forward |

### Risk scoring (Python)

| Variable | Default | Meaning |
|---|---|---|
| `RISK_ADDR` | `0.0.0.0:50071` | gRPC listen address |
| `RISK_RULES` | `rules/default.yaml` | Rules, including shadow rules that record without acting |
| `RISK_MODEL_REGISTRY` | `models/registry.yaml` | Names the champion, which scores, and any challenger, which scores the same payments in shadow and is logged as `risk.challenger`; reread when the file changes where it is writable |
| `RISK_MODEL` | empty | Pins one model file, with its metadata beside it, in place of the registry |
| `RISK_DRIFT_WINDOW`, `RISK_DRIFT_EVERY`, `RISK_DRIFT_PSI` | `2000`, `500`, `0.2` | Every `RISK_DRIFT_EVERY` scores, the population stability index of the last window of champion scores against the training distribution; at or above the threshold a `risk.drift` event is logged and the `risk-model-drift` CloudWatch alarm notifies the security topic |
| `RISK_MODEL_ENABLED` | `true` | Kill switch: `false` runs rules only |
| `RISK_BLOCKLIST` | empty | Comma list of email hashes |
| `RISK_LABELS_PATH` | `labels.jsonl` (`/tmp/labels.jsonl` in the image) | Where reported outcomes are appended for retraining; a label is recorded once per idempotency key |
| `REDIS_URL` | empty | Velocity windows shared by every replica; empty keeps them in process |
| `RISK_REDIS_TIMEOUT_MS` | `20` | Redis timeout; on an error scoring continues without velocity and `velocity_degraded` is set |

Models change through `python -m risk_scoring.registry` (in `services/risk-scoring/python`):

| Command | Effect |
|---|---|
| `challenger <version> --by <name>` | Sets the challenger |
| `request --by <name>` | Asks for its promotion |
| `approve --by <name>` | Makes it the champion; refused for the name that asked (compared without case or surrounding spaces) |
| `cancel --by <name>` | Drops a pending request |

Each step is appended to `models/promotions.jsonl`. Names are not authenticated: the registry and its
log are committed and reviewed, and the image ships the registry read-only, so a promotion reaches
production with a release. With a challenger set, the service logs one `risk.challenger` line per
scored payment in addition to its own.

### Payments core (Kotlin)

| Variable | Default | Meaning |
|---|---|---|
| `SERVER_PORT` | `8080` | HTTP port of the public API and the actuator |
| `DATABASE_URL`, `DATABASE_USER`, `DATABASE_PASSWORD` | local PostgreSQL | The ledger, payments, receipts and outbox |
| `API_KEYS` | empty | Comma-separated entries of `sha256hex:tenant:scope scope`, matched against the `X-API-Key` header |
| `OPERATOR_TOKEN_PUBLIC_KEY` | empty | Base64 of the operator console's P-256 public key (PEM); operator tokens are refused when empty |
| `OPERATOR_TOKEN_ISSUER` | `payorch-console` | Expected `iss` of operator tokens |
| `KAFKA_BROKERS`, `KAFKA_TOPIC` | empty, `payorch.events.v1` | Outbox events are published here, keyed by aggregate; empty writes `EVENTS_FILE` (`events.jsonl`) instead |
| `KAFKA_TLS`, `KAFKA_USERNAME`, `KAFKA_PASSWORD` | `true`, empty, empty | TLS, and SCRAM-SHA-512 when a username is set |
| `ROUTER_TARGET`, `CONNECTOR_TARGET`, `RISK_TARGET`, `PAYOUT_TARGET` | `localhost:50062`, `localhost:50063`, `localhost:50071`, `localhost:50064` | gRPC targets |
| `TEMPORAL_TARGET` | empty | Temporal frontend. When set, each charge runs as a workflow and this process is also a worker; empty runs the charge in the request |
| `TEMPORAL_NAMESPACE`, `TEMPORAL_TASK_QUEUE` | `default`, `payments-core` | Namespace and task queue of the payment workflows |
| `RISK_FAIL_OPEN_BELOW_MINOR` | `5000` | Below this amount a risk outage lets the payment continue; at or above it the payment fails closed |
| `CASES_TOPIC`, `CASES_CONSUMER_GROUP`, `CASES_OFFSET_RESET` | `payorch.rule.v1`, `payments-core-cases`, `latest` | With `KAFKA_BROKERS` set, live `rule.fired` events on this topic open alert cases; the group commits after each batch, reads a failed batch again from its first offset, and passes over a record that failed five times |
| `NETWORK_CHECKS_MAX_AGE` | `30d` | AVS and CVV results of a payment method's last authorization are sent to risk while younger than this |
| `RECONCILE_EVERY` | `30s` | Interval of the reconciler and the case sweep |
| `UNKNOWN_GIVE_UP_AFTER` | `30m` | An `UNKNOWN` payment the processor has no record of is marked `failed` after this long |
| `AUTHORIZATION_EXPIRY` | `7d` | An authorization not captured within this time is voided at the processor |
| `CHARGE_TIMEOUT` | `60s` | How long the API waits for the charge workflow before answering with the payment as it stands |

### Payout gateway (Kotlin)

| Variable | Default | Meaning |
|---|---|---|
| `PORT` | `50064` | gRPC port; serves `payouts.v1`, `calendar.v1` and the gRPC health service |
| `CUTOFFS` | `classpath:cutoffs.yaml` | Cutoffs per rail and per provider; a provider entry applies only when it is earlier |
| `DATABASE_URL`, `DATABASE_USER`, `DATABASE_PASSWORD` | local PostgreSQL | Payouts, batches and the outbox |
| `PAYOUT_PROVIDER_TARGET` | empty | A `payout.v1` provider over gRPC (the connector gateway's simulator locally); empty uses the built-in simulated provider |
| `KAFKA_BROKERS`, `KAFKA_TOPIC` | empty, `payorch.events.v1` | Outbox events are published here, keyed by aggregate; empty writes `EVENTS_FILE` (`events.jsonl`) instead |
| `KAFKA_TLS`, `KAFKA_USERNAME`, `KAFKA_PASSWORD` | `true`, empty, empty | TLS, and SCRAM-SHA-512 when a username is set |
| `RELEASE_LEAD`, `RELEASE_EVERY` | `10m`, `60s` | Batches are released this long before their cutoff, checked this often; a release a crash interrupted is finished by the next run |

### Assistant (Python)

| Variable | Default | Meaning |
|---|---|---|
| `ASSISTANT_MODEL_ID` | required | Bedrock model or inference profile id for conversation |
| `EMBEDDING_MODEL_ID` | empty | Bedrock embedding model for the knowledge index; empty uses a local hashing embedder |
| `GUARDRAIL_ID`, `GUARDRAIL_VERSION` | empty, `DRAFT` | Bedrock guardrail applied to every conversation; from the `aws-bedrock` Terraform outputs |
| `CORE_BASE_URL` | `http://payments-core:8080/v1` | Read tools call the payments core with the caller's own credential |
| `ASSISTANT_ADR_DIR` | `docs/adr` | ADRs indexed beside the playbooks in `knowledge/` |
| `ASSISTANT_EVAL_MODEL` | empty | Bedrock model id for `python -m assistant.evals`; empty runs the answer evals on the scripted model |

### Operator console (Next.js)

| Variable | Default | Meaning |
|---|---|---|
| `CORE_BASE_URL` | empty | The payments core's API base; empty runs the built-in demo backend |
| `CONSOLE_TOKEN_KEY` | empty | Base64 of a P-256 private key (PKCS 8 PEM) that signs two-minute operator tokens for the payments core |
| `CONSOLE_TOKEN_ISSUER` | `payorch-console` | `iss` of those tokens |
| `ASSISTANT_URL` | empty | The assistant service; with a live payments core it adds the assistant panels to the overview and payment pages |
| `SESSION_SECRET` | required in production | At least 32 characters; signs the session cookie |
| `OIDC_ISSUER` | empty | OpenID Connect provider for single sign-on (authorization code with PKCE); setting it disables persona sign-in |
| `OIDC_CLIENT_ID`, `OIDC_REDIRECT_URI` | required with `OIDC_ISSUER` | The console's client id, and `https://<console>/api/session/oidc/callback` |
| `OIDC_CLIENT_SECRET` | empty | For a confidential client; a public client signs in with PKCE alone |
| `OIDC_SCOPES` | `openid profile email` | Scopes requested |
| `OIDC_ROLE_CLAIM`, `OIDC_TENANT_CLAIM` | `payorch_role`, `payorch_tenant` | ID token claims that give the operator's console role (`ops`, `finance`, `risk`, `viewer`) and tenant; a token without both is refused |
| `DEMO` | empty | `true` allows persona sign-in and the demo backend in production; they are refused otherwise |

## Security model

- **Card data** exists in plaintext only inside the token vault, briefly, in zeroized buffers.
  Forward sends it to allow-listed processor hosts without returning it to the caller. The token vault
  and the connector gateway are the cardholder data environment and run on a tainted node pool
  behind default-deny NetworkPolicy (ADR 9). Terraform defines their security groups, and the chart
  attaches them to the pods with a SecurityGroupPolicy.
- **Sessions** live in the operator console's server. The browser holds an httpOnly, SameSite strict, Secure
  (in production) cookie that carries identity claims and never a token. The BFF forwards a closed
  allow list of operations (ADR 4). Persona sign-in and demo data are refused in production unless
  `DEMO=true`.
- **Permissions** are codes (ADR 3). The operator console's BFF enforces them, and the payments core enforces
  them again: its permission guard reads each operation's `x-required-permissions` from the OpenAPI
  document, and operator tokens name a role whose permissions the core's own role table decides.
- **Idempotency** is end to end: a `requestId` on every create and mutating call, an idempotency key
  on every processor attempt, deduplication of every inbound webhook and every routing outcome.
- **Inbound webhooks** are verified by the adapter (signature, five-minute timestamp tolerance, event id)
  before anything trusts them, and acknowledged only after they are published. **Outbound webhooks**
  are specified in the contract (signed, secret rotation with an overlap).
- **Service identity**: every workload runs in an Istio mesh that accepts only mTLS. Each service's
  AuthorizationPolicy admits callers by the service account in their certificate, in addition to
  NetworkPolicy (ADR 15). The token vault identifies its callers the same way.
- **Network egress** from the cardholder data environment and every service that calls the internet
  leaves through the egress firewall's domain allow list. Internet egress defaults to port 443
  (`egressInternetPorts`); the payments core also opens 7233 to Temporal Cloud.
- **Controls** are tagged on every cloud resource and Kubernetes workload from one matrix that maps
  to PCI DSS v4.0.1, SOC 2, ISO 27001:2022 and HIPAA (ADR 10, PP-06).

## Reporting a vulnerability

Report a vulnerability privately to the repository owner rather than in a public issue.
