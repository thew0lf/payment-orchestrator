# 3. Permission model: codes, a scope tree, DENY precedence and a ceiling rule

## Status

Accepted

## Context

Payment platforms fail authorization in predictable ways: controllers that authenticate but do not
check permissions, role names hard-coded in handlers, platform staff who bypass checks by scope,
and grants that let an administrator confer more than they hold. The design note
`docs/design/rules-engine-integrations-authz.md` records these as requirements.

## Decision

- Routes require **permission codes** (`payments:refund`, `routing:manage`), never role names.
  Roles are bundles of codes. `resource:*` and `*` wildcards exist; API keys never get wildcards.
- **Scopes form a tree**: platform, tenant, brand, merchant account. Effective permissions are
  assignments at a scope, plus direct ALLOW grants, minus DENY grants, plus the parent's effective
  set. A DENY wins over an inherited wildcard and is carried down.
- **Ceiling rule**: no one confers a permission they do not hold at that scope, and an assignment's
  expiry is capped at the assigner's own.
- A **global guard** enforces this on every route; public routes are an explicit, tested registry.
- Every `tenant_id`, `brand_id` or `merchant_account_id` in a request must be the caller's scope or
  beneath it, checked before the handler runs.
- **Field policy** shapes answers: per resource, which fields a caller may read, filter, sort and
  write. Unknown and hidden fields fail identically.

## Consequences

Every guard reads the same declarative permission file the seed migrations are generated from, so
there is one source of truth. The operator console mirrors the codes to hide actions, but the core
enforces them again on every call. The dashboard's BFF allow list and its unit tests show the
pattern in this repository.
