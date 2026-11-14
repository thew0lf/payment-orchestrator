# Design note: rules engine, integrations settings, alerts and the authorization model

Status: reviewed ideas from two earlier internal prototypes, adapted for this platform. Where a decision is taken it is marked **Adopt**; where it is deliberately not carried over it is marked **Drop**; where it needs an ADR it is marked **ADR**.

Sources are internal and are not named in this repository.

## 1. Rules engine

### What the prototype got right

- **One rule shape for every tenant-configurable decision.** A rule is `scope + filter tree + effects + schedule + lifecycle`. The filter tree is `{type: group, op: all|any, children: [cond | group]}` with nesting capped at one level. One level is enough for operators to read a rule back as a sentence, and it keeps the evaluator trivially bounded.
- **Operators typed by field.** `equals, not_equals, is_any_of, is_none_of, contains, starts_with, ends_with, is_over, is_under, between, matches, not_matches`, filtered by field type (picker, text, number, money, date). Regex operators are gated behind an "advanced" rule type.
- **Lifecycle with a shadow stage.** `draft -> shadow -> live -> archived`. Shadow evaluates against live traffic and records what would have fired without applying effects. Promotion from shadow to live on any rule with a money-affecting effect requires two-person approval.
- **Simulator and fires history.** A page where an operator pastes or picks a context, runs every rule in scope, and sees which fired and why, backed by a ring buffer of recent fires. This is the single best operator-trust feature in the prototype.
- **Data-driven rule switching, no code evaluation.** Matches the routing decision already made for this platform (see PP-01 Section 07).
- **Audit entry on every mutation** (created, updated, toggled, archived, duplicated, created from template), with before and after.
- **Templates** that seed a rule and record the template id in the audit trail.
- **Preview sentence** generated from the tree ("When all of (brand is Amex, amount is over $500) then require step-up"), rendered identically in the builder, the detail page and the list.

### How it maps onto this platform

The platform already has three places that are rules in disguise. All three should share the rule shape above and one evaluator per core language, so a tenant learns one builder.

| Surface | Scope levels | Fields (examples) | Effects |
|---|---|---|---|
| Routing config switching (PP-01 §07) | tenant, brand | attempt_kind, card_brand, bin_prefix, customer_country, amount, continuity_level | `use_config <name>` |
| Risk policy (PP-01 §08) | tenant, brand | model_score, velocity_*, email_domain, bin_country vs billing_country, amount, payment_method_type | `approve`, `review`, `step_up`, `decline`, `notify <alert group>` |
| Operational alerts (PP-01 §13) | platform, tenant, merchant account | approval_rate, cap_utilization, circuit_state, latency_p95, chargeback_ratio, ach_return_rate | `notify <alert group>`, `open_circuit` (platform only, never a tenant effect) |

**Adopt:** the rule shape, operators, one-level nesting cap, shadow stage, two-person promotion for money-affecting effects, simulator with fires history, audit on every mutation, generated preview sentence.

**Adopt with change:** scope. The prototype's scope ladder was domain-specific. Ours is `platform -> tenant -> brand -> merchant account`. A rule at a higher scope applies to everything beneath it; a lower-scope rule of the same kind wins on conflict; platform-scope rules cannot be overridden by tenants.

**Drop:** effects that reach outside payments (feature toggles, SSO requirements, document requirements, redirects). They belong to a product settings area, not the payments platform.

**ADR:** one evaluator per core language versus a single Go evaluator exposed over gRPC. The polyglot principle argues for per-language implementations behind one contract test suite; latency on the routing path argues for in-process evaluation. The router (Go) and the risk rules (Python) each evaluate in process against the shared fixtures in `contracts/rules`.

**Contract:** the filter tree is `contracts/rules/filter.schema.json`, with fixtures in `contracts/rules/fixtures.yaml` that the router (Go) and the risk rules (Python) both pass. The OpenAPI schema `RuleFilter` is built from it and used by routing config rules and alert subscriptions. `rule.fired` in `contracts/events` records shadow and live fires with rule id, version, scope and effects.

## 2. Integrations settings

The prototype's integrations page modeled each vendor as a card with category, connection status (`connected, partial, error, configured`), environment (`sandbox, live`), last sync, credential fields and a "rules that reference this integration" panel.

**Adopt:**

- Processors, payout providers, vaults, risk data providers, email and SMS providers, SSO and ERP exports are all **integrations** with one card shape and one status enum. For processors and payout providers the card is backed by the connector gateway's `Describe` call (capabilities, adapter version, acquirer group) and the router's health view (circuit, approval rate, caps).
- **Credentials are references, never values.** The card shows the secret reference, who rotated it and when, and a "rotate" action that writes to the secrets manager. Matches `credential_ref` already in the contracts.
- **Impact panel:** every rule, routing config and merchant account that depends on the integration, so disabling one shows what breaks first.
- **Sandbox and live are separate integrations**, not a toggle on one. A merchant account binds to exactly one.

**Drop:** vendor logos in the repository. The platform is vendor neutral; cards render an initial or a generic icon.

## 3. Alert groups and delivery

The prototype separated **alert groups** (named sets of channels: email, chat webhook, pager) from the rules that notify them, kept a delivery history per group, and guarded deletion with a dependent-rules check.

**Adopt** as is. Alert groups are the `notify` target for rules at every scope. Delivery history is derived from `rule.fired` events, not stored separately. Deleting a group with dependent rules is refused until the rules are retargeted.

## 4. Authorization model

The second source is a detailed read of a production NestJS platform's auth and RBAC. The design below takes what was sound and designs out the gaps that read found.

### Adopt

- **Permission codes, not role names, at the route.** `resource:action` strings (`payments:read`, `payments:refund`, `routing:manage`, `merchant_accounts:manage`, `rules:promote`), with `resource:*` and `*` wildcards. Guards declare required codes; roles are bundles of codes. Code never checks a role name.
- **Scope tree with inheritance and explicit DENY.** Scopes are `platform -> tenant -> brand -> merchant account`. Effective permissions at a scope are role assignments at that scope, plus direct ALLOW grants, minus DENY grants, plus the parent's effective set recursively. A DENY wins over an inherited wildcard and is carried down.
- **Ceiling rule.** No one can confer a permission they do not hold at that scope, and an assignment's expiry is capped to the assigner's own. Platform-only codes can be conferred only at platform scope by a platform-scope holder.
- **System roles are immutable; custom roles are tenant-owned.** Seeded system roles (platform admin, tenant admin, brand admin, finance, risk ops, support, viewer) cannot be renamed or re-permissioned; tenants create custom roles under the ceiling rule.
- **Scope resolution on every request.** Any `tenant_id`, `brand_id` or `merchant_account_id` named in the path, query or body must be the caller's own scope or beneath it, or the request is refused before the handler runs.
- **API keys:** random key with a per-key prefix, SHA-256 hash stored, plaintext shown once, bound to exactly one tenant and optionally one brand, with a closed scope list that maps onto permission codes and no wildcard. Validation compares hashes in constant time.
- **Refresh token rotation with family revocation.** A refresh token presented after it was rotated beyond a short grace window revokes every live session for that principal.
- **Public route registry with a test.** Every route reachable without credentials is listed with a reason and its throttle, and a test fails when the list and the code disagree.
- **Generic, constant-time failure responses** for sign-in, reset and verification flows.

### Design out (gaps the source read found, stated as requirements here)

1. **A global guard, always.** Authentication and permission enforcement are registered at the application level with an explicit `@Public()` opt-out that lands in the registry above. A controller cannot be unguarded by omission. (The source had 53 of 180 controller files authenticating without permission checks and no global guard.)
2. **No token in query parameters.** Server-sent events authenticate with a short-lived, single-purpose ticket minted from the session, not the access token.
3. **Short access tokens in every environment**, not only production. 15 minutes everywhere; the development convenience is a longer refresh token, never a longer access token.
4. **MFA and account lockout are in scope for v1** for every staff and tenant-admin principal. TOTP or WebAuthn, with lockout after a small number of failures and a per-account cooldown that does not leak account existence.
5. **Tokens in `httpOnly`, `SameSite` cookies**, never `localStorage`. The Next.js server (the only BFF) owns the session; the browser never holds a bearer token.
6. **Role checks never bypassed by scope.** The source let any platform-scope user pass any role check. Here, platform scope changes which codes are held, not whether checks run.
7. **Revocation list consulted by every guard**, including end-customer and portal tokens, not only staff tokens.
8. **One source of truth for role permissions.** Permissions seeded by migrations, with the seed generated from the same declarative file the migration is generated from. No second hand-maintained list.
9. **Permission cache invalidated on every grant, deny and assignment change**, not only on unassignment.
10. **Rate limits that hold when optional defenses are off.** A CAPTCHA being disabled must not disable the hourly cap behind it.

### Field policy: shape, not just actions

A second source, an API authorization design for a resource API, adds the layer permission codes do not cover: which fields a caller may read, filter, sort, search, request values for and write. Adopted as follows.

- Each resource ships a declarative schema (field, type, tags such as `financial` or `pii`, allowed ops). Named field sets bind roles to subsets per op. Policy is YAML validated by a JSON Schema and compiled in CI; the runtime never evaluates code.
- `GET /{collection}:describe` reports the caller's effective sets. Clients request the intersection of what the screen wants and what the caller may have.
- An unknown field and a hidden field produce a byte-identical 400 with the same cost, so a caller cannot probe the schema through `fields`, `filter`, `orderBy` or `:fieldValues`.
- Sort keys the caller may not read are projected internally for ordering and page tokens and removed before serialization.
- Page tokens are bound to the caller's effective scope and field set, so a token cannot be replayed after a role change.
- Writes are bounded by a writable set; `updateMask` paths outside it are 400 `invalid-update-mask`.

Permission codes answer "may this principal perform this action at this scope"; field policy answers "what shape does the answer take". Both are declared, compiled and tested, never hand-wired in controllers.

### Relationship to the contracts

The OpenAPI document declares a single bearer scheme today. It should gain:

- Done: `securitySchemes.apiKey` (header `X-API-Key`) with the closed scope list as `x-scopes`; `:describe` on every searchable or filterable resource with field policy.
- Per-operation `x-required-permissions` listing the permission codes, so the generated SDK docs and the permission guard are driven by the same file and a test can diff them.

### ADRs to write

- ADR: permission model (codes, scope tree, DENY precedence, ceiling rule).
- ADR: session model (cookie-held sessions via the BFF, 15-minute access tokens, rotation with family revocation, MFA required for staff).
- ADR: rules engine evaluator placement (in-process per core versus shared service).

## 5. Where this lands in the document series

- PP-02: dashboard screens for Rules, Integrations and Alerts, and the authorization scope diagram.
- PP-03: the three ADRs above.
- PP-04: the rule shape and the permission code conventions as engineering standards.
