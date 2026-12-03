# 5. Rules evaluation stays in process, one evaluator per language

## Status

Accepted

## Context

Routing configuration switches, risk policy and operational alerts all use one rule shape: scope,
a filter tree nested at most one level, effects, and a lifecycle with a shadow stage. Each service
can evaluate rules in process, or one shared evaluator service can evaluate them over gRPC. The
routing path has a latency budget of a few milliseconds, and a network hop per rule set would spend
most of it.

## Decision

Evaluate in process. Each language that evaluates rules (Go in the router, Python in risk scoring,
TypeScript in the operator console's rule builder) implements the same small evaluator: no code
evaluation, typed operators, bounded depth. Each test suite runs the shared rule, context and
expected-result fixtures in `contracts/rules/fixtures.yaml`.

## Consequences

The platform maintains three small evaluators instead of one service, and the shared fixtures hold
them to the same results. Rules stay data: operators read them back as sentences, shadow mode
records what would have fired, and promoting a money-affecting rule needs two people. The router's
configuration rules (`services/router/go`) are the first implementation.
