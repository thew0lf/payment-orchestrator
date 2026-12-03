# Getting started

Everything runs natively. There is no Docker on the laptop path: toolchains come from
[mise](https://mise.jdx.dev), the stack runs under [process-compose](https://github.com/F1bonacci/process-compose),
and Redis is a local binary. Containers exist only for the Kubernetes deploy, and CI builds them.

## 1. Toolchains

```bash
mise install          # Java 25, Kotlin, Go, Python, Node, Rust, buf, Redis, process-compose, jq
deploy/local/init.sh  # fresh random development keys in deploy/local/.env (git ignored)
```

## 2. Run the stack

```bash
process-compose -f deploy/local/process-compose.yaml up
```

Redis starts first; the router and ingester wait for it, and the ingester waits for the connector
gateway. Ports are listed in [`deploy/local/ports.md`](../deploy/local/ports.md). The console is at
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
```

The script calls the router and connector exactly as the payments core does, over the Connect JSON
protocol, so every request is readable with `curl`. The amount's cents choose the simulator's
scenario:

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

Try one by hand:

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
| Contracts | `python contracts/openapi/build.py` then `git diff` (no change means in sync), `buf lint contracts/proto`, `python scripts/validate-events.py` |
| Go services | `go test -race ./...` in each `services/*/go` |
| Token vault | `cargo test` in `services/token-vault/rust` |
| Risk scoring | `python -m pytest` in `services/risk-scoring/python` |
| Console | `npm test` and `npm run e2e` in `apps/admin-dashboard` |
| Terraform | `python -m pytest infra/terraform/tests` and `checkov -d infra/terraform/modules` |
| Helm values | `python deploy/helm/check.py` |

CI runs all of them on every pull request, plus `tofu validate`, Helm rendering with kubeconform and
Checkov, image builds, and a rebuild of every `go.sum` from the checksum database to prove it matches.

## 5. Deploy

Infrastructure is in [`infra/terraform`](../infra/terraform/README.md): `envs/aws-prod` for the primary
region and `envs/gcp-edge` for the edge. Services deploy with the one chart in
[`deploy/helm`](../deploy/helm/README.md), a values file per service, images pinned by digest.
