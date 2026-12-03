# 4. Session model: the Next.js server holds the session; the browser holds no token

## Status

Accepted

## Context

A bearer token in `localStorage` is readable by any script that runs on the page, and an operator
console for a payment platform is a prime target for that. Long-lived access tokens in development
tend to carry over into production habits.

## Decision

- The Next.js server is the only BFF. The browser holds a 30-minute, HMAC-signed session cookie
  (`httpOnly`, `SameSite=Strict`) with identity claims and no token.
- For each call, the server mints a two-minute ES256 token naming the operator, tenant and role,
  and forwards only operations on a closed allow list. The payments core accepts operator tokens of
  at most five minutes and derives permissions from its own role table.
- Single sign-on through OIDC (`OIDC_ISSUER`) uses the authorization code flow with PKCE, and the
  identity provider enforces MFA. Persona sign-in is refused whenever an issuer is set. Personas
  exist only in development or when `DEMO=true` is set.

## Consequences

The BFF is a security boundary and is tested as one (`apps/admin-dashboard/tests/bff.test.ts`): a
route not on the allow list returns 404 whether or not the caller is signed in. The payments core
still checks every permission; the BFF only narrows what the operator console can reach.
