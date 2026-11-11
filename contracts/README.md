# Contracts

The contracts are the constant in a polyglot system. Every service, in every language, is generated from or tested against the files in this directory. Nothing here is specific to a language or a vendor.

| Directory | Format | Governs | Consumed by |
|---|---|---|---|
| `openapi/` | OpenAPI 3.1 | The public tenant API of the payments core | Kotlin, Go and TypeScript cores (Schemathesis contract tests), the admin dashboard, generated SDKs |
| `proto/` | Protobuf 3 with Buf | Internal service contracts: connector, router, risk, vault, payouts, and the event envelope | Every internal service, gRPC conformance tests, simulators |
| `events/` | JSON Schema 2020-12 | Event bodies written to the transactional outbox and published to Kafka | Producers (validate before write), consumers (validate on read), the tenant event feed and webhooks |

## Rules

1. Money is integer minor units plus an ISO 4217 code, everywhere. No floats.
2. Every mutating call carries an idempotency key. Same key and same body replay the original result.
3. Processor calls that time out or return an ambiguous answer produce `UNKNOWN`, never a decline. The reconciler owns `UNKNOWN`; nothing re-charges from it.
4. Raw PANs and bank account numbers exist only inside the vault zone. Every other contract carries tokens and non-sensitive facts.
5. Decline codes are normalized to the shared taxonomy before leaving a connector; the raw code travels alongside for audit.
6. Refunds, voids and rebills stay on the merchant account that approved the original payment.
7. Breaking changes bump the major version (`v1` to `v2`) and ship beside the old version. `buf breaking` and Redocly diff run in CI.

## Versioning

- Protobuf packages carry the version in the package name: `payorch.connector.v1`.
- OpenAPI carries it in the file name and the base path: `payment-orchestrator.v1.yaml`, `/v1`.
- Event schemas carry it in the file name and `schema_version` in the envelope: `payment.captured.v1.json`.

## Linting

```sh
cd contracts/proto && buf lint && buf breaking --against '.git#subdir=contracts/proto'
redocly lint --config redocly.yaml contracts/openapi/payment-orchestrator.v1.yaml
python3 scripts/validate-events.py        # schema check, every $ref resolved, minimal instance validated, catalog consistency
```

## Code generation

`contracts/proto/buf.gen.yaml` generates Go (connect-go), Java and Kotlin (grpc-java), Python, TypeScript (protobuf-es) and Rust (prost and tonic). Each service runs `buf generate` in its own build; generated code is not committed.

The TypeScript SDK and the dashboard client are generated from the OpenAPI document with `openapi-typescript`. Other language SDKs use `openapi-generator` from the same file.

## Event catalog

`events/catalog.json` lists every event type, its aggregate, Kafka topic (`payorch.<aggregate>.v1`) and partition key (`aggregate_id`). CI fails if a schema file exists without a catalog entry or the reverse.
