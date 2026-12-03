# 5. Rules evaluation stays in process, one evaluator per language

## Status

Accepted

## Context

Routing config switching, risk policy and operational alerts all use one rule shape (scope, a
filter tree nested at most one level, effects, lifecycle with a shadow stage). The rule can be
evaluated in process by each service, or by one shared evaluator service over gRPC. The routing
path has a latency budget of a few milliseconds; a network hop per rule set would spend most of it.

## Decision

Evaluate in process. Each language that evaluates rules (Go in the router, Python in risk, Kotlin in
the core for alerts) implements the same small evaluator: no code evaluation, typed operators,
bounded depth. One shared fixture set in `contracts/` of rule, context and expected result will run
against every implementation in CI (backlog A6).

## Consequences

Three small evaluators instead of one service, kept honest by shared fixtures. Rules stay data:
operators read them back as sentences, shadow mode records what would have fired, and promotion
of a money-affecting rule needs two people. The router's config rules (`services/router/go`) are
the first implementation.
