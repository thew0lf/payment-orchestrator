# Getting started

Everything runs natively; the local setup uses no Docker. Toolchains come from
[mise](https://mise.jdx.dev), the stack runs under [process-compose](https://github.com/F1bonacci/process-compose),
and Redis is a local binary. Containers exist only for the Kubernetes deployment, and CI builds them.

## 1. Toolchains

```bash
mise install          # Java 25, Kotlin, Go, Python, Node, Rust, buf, Redis, process-compose, jq
deploy/local/init.sh  # fresh random development keys in deploy/local/.env and deploy/local/.env.vault (git ignored)
```

PostgreSQL (`initdb`, `postgres`, `pg_isready`, `createdb`) must be on `PATH`; `mise install` does not
provide it.

## 2. Run the stack

```bash
process-compose -f deploy/local/process-compose.yaml up
```

Redis and PostgreSQL start first. Each service then waits for its dependencies:

| Service | Waits for |
|---|---|
| Risk scoring, router | Redis |
| Webhook ingester | Redis, connector gateway |
| Payout gateway | PostgreSQL, connector gateway |
| Payments core | PostgreSQL, router, connector gateway, risk scoring, payout gateway |

Ports are listed in [`deploy/local/ports.md`](../deploy/local/ports.md). The operator console is at
<http://localhost:3000>; pick a persona to sign in.

## 3. Watch a charge move

```bash
deploy/local/smoke.sh
```

```
1 · approved charge
        hop 0  ma_cobalt_rebill   APPROVED
  ok  approved COB_0000000005
2 · issuer outage on acq_north, cascaded
        hop 0  ma_atlas_1         DECLINED     ISSUER_UNAVAILABLE
        hop 1  ma_beacon_1        APPROVED
  ok  cascaded, approved BEA_0000000007
3 · lost answer, resolved by GetStatus
        hop 0  ma_atlas_1         UNKNOWN
  ok  reconciler finds it captured at ma_atlas_1 (ATL_0000000008)
4 · signed webhook, then a replay
  ok  accepted
  ok  replay acknowledged and deduplicated
  ok  bad signature rejected
5 · payments core, public API
  ok  charge captured (pay_...)
  ok  same requestId replays the same payment
  ok  same requestId, different body: 422
  ok  issuer outage cascaded inside the core (2 attempts)
  ok  stale If-Match: 412
  ok  manual capture
  ok  partial refund
  ok  void after capture: 409
  ok  ledger balances
6 · payouts
  ok  a raw account number is refused
  ok  payout batched for <date> as CCD+
  ok  same requestId, same payout
  ok  batched payout canceled
```

Sections 1 to 4 call the router, connector gateway and webhook ingester the way the payments core
does, over the Connect JSON protocol, so every request is readable with `curl`. Sections 5 and 6 call
the payments core's public API with `CORE_API_KEY`.

### Simulator scenarios

The cents of the amount choose the simulator's scenario:

| Cents | Result |
|---|---|
| `.05` | do not honor (soft; cascade) |
| `.51` | insufficient funds (soft; retry later) |
| `.43` | lost or stolen (hard; stop) |
| `.54` | expired card (hard; customer action) |
| `.65` | 3DS challenge unless `authenticationRef` is set |
| `.91` | issuer unavailable on `proc_atlas` only, so a cascade to another acquirer succeeds |
| `.96` | processor unavailable (technical; counts toward the circuit breaker) |
| `.99` | approved at the processor, but the answer is lost: `UNKNOWN` |
| anything else | approved |

### Call the router by hand

```bash
curl -s -X POST -H 'content-type: application/json' http://127.0.0.1:50062/payorch.router.v1.RouterService/Route -d '{
  "context": {"tenant": {"tenantId": "ten_demo"}}, "paymentId": "pay_1", "kind": "ATTEMPT_KIND_INITIAL",
  "amount": {"amountMinor": "2500", "currency": "USD"},
  "paymentMethod": {"card": {"brand": "CARD_BRAND_VISA", "fingerprint": "fp_1"}}, "customerId": "cus_1"}' | jq
```

The response names the selected account, the cascade, the config version and a reason for every
account that was or was not eligible.

## 4. Tests

| Part | Command |
|---|---|
| Contracts | `python3 contracts/openapi/build.py` then `git diff` (no change means in sync), `buf lint contracts/proto`, `python3 scripts/validate-events.py` |
| Go bindings | `contracts/scripts/gen-go.sh` then `git diff contracts/gen/go` |
| Go services | `go test -race ./...` in `contracts/gen/go` and each `services/*/go` |
| Kotlin services | `./gradlew build` in `services/payments-core/kotlin` and in `services/payout-gateway/kotlin` |
| Token vault | `cargo test` in `services/token-vault/rust` |
| Risk scoring | `python3 -m pytest` in `services/risk-scoring/python` |
| Assistant | `python3 -m pytest` in `services/assistant/python` |
| Data jobs | `python3 -m pytest` in `services/data-jobs/pyspark` |
| Operator console | `npm test` and `npm run e2e` in `apps/admin-dashboard` |
| Terraform | `python3 -m pytest infra/terraform/tests` and `checkov -d infra/terraform/modules` |
| Detections and log redaction | `python3 -m pytest infra/detections/tests deploy/logging/tests` |
| Helm values | `python3 deploy/helm/check.py` |
| Admission policies | `kyverno test deploy/policy/tests` |

CI runs each suite on pull requests that change its paths. CI also runs `tofu validate`, Helm
rendering with kubeconform and Checkov, image builds, and a rebuild of every `go.sum` from the
checksum database to prove it matches.

## 5. Deploy

Infrastructure is in [`infra/terraform`](../infra/terraform/README.md): `envs/aws-prod` for the primary
region and `envs/gcp-edge` for the edge. Services deploy with the single chart in
[`deploy/helm`](../deploy/helm/README.md), with one values file per service and images pinned by digest.
