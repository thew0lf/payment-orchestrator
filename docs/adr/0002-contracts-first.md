# 2. Contracts first: OpenAPI generated, Protobuf between services, schemas for events

## Status

Accepted

## Context

Five languages cannot share code, so they share contracts. A hand-written OpenAPI document drifts
from its conventions within weeks. Protobuf without breaking-change checks drifts between services.
Events without schemas become a contract nobody owns.

## Decision

- `contracts/openapi/build.py` generates the public API from a resource model, so every collection
  has the same list, search, filter, field policy, idempotency and error shapes. Redocly lints the
  output in CI.
- Services communicate over gRPC (Connect where a service is written in Go), with Protobuf in
  `contracts/proto`. `buf lint` and `buf breaking` against main run on every change.
- Events carry a typed envelope and a JSON body validated against `contracts/events`.
- Generated code is per language. Go bindings are committed under `contracts/gen/go`, and CI fails
  if regeneration produces a diff. The operator console's API types are regenerated and diffed the
  same way.

## Consequences

Adding a field is cheap; removing one is deliberate. The cost is a generation step in every build
and a review habit: contract changes land first, in their own commit, and implementations follow.
