# 3. Permission model: permission codes read from the contract, one tenant per principal

## Status

Accepted

## Context

Payment platforms fail authorization in predictable ways: controllers that authenticate but do not
check permissions, role names hard-coded in handlers, platform staff who bypass checks by scope,
and grants that let an administrator confer more than they hold. The design note
`docs/design/rules-engine-integrations-authz.md` records these as requirements.

## Decision

- Routes require **permission codes** (`payments:refund`, `routing:manage`), never role names.
- A **global guard** reads each operation's codes from `x-required-permissions` in the generated
  OpenAPI document, so the contract and the enforcement read one list. A request to the public API
  that matches no documented operation returns 404.
- A **principal** is one tenant and a closed set of codes. API keys carry their codes. Operator
  tokens name a role, and the payments core's role table maps the role to codes. Wildcards are
  refused for keys and for roles.
- Every query is bound to the principal's tenant.

## Consequences

The OpenAPI document is the single source of truth for what each operation requires, and a route
without `x-required-permissions` fails at startup. The operator console mirrors the codes to hide
actions, and the payments core enforces them again on every call. The operator console's BFF allow
list and its unit tests show the pattern in this repository.
