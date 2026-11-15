# 4. Session model: the Next.js server holds the session; the browser holds no token

## Status

Accepted

## Context

A bearer token in `localStorage` is readable by any script that runs on the page, and an operator
console for a payment platform is exactly the target for that. Long-lived access tokens in
development tend to leak into production habits.

## Decision

- The Next.js server is the only BFF. The browser holds an `httpOnly`, `SameSite=Strict`, signed
  session cookie with identity claims and no token; the server looks up the core's bearer token
  server side and forwards a closed allow list of operations.
- Access tokens live 15 minutes in every environment. Refresh tokens rotate; a rotated token
  presented again revokes the whole token family.
- Staff and tenant administrators use MFA (TOTP or WebAuthn) with lockout and a cooldown that does
  not reveal whether an account exists.
- Server-sent events authenticate with a short, single-purpose ticket, never a token in the query.
- Single sign-on through OIDC (`OIDC_ISSUER`) refuses persona sign-in whenever an issuer is set.
  Personas exist only in development or when `DEMO=true` is set, and production refuses them
  otherwise.

## Consequences

The BFF is a security boundary and is tested as one (`apps/admin-dashboard/tests/bff.test.ts`): a
route not on the allow list is a 404 whether or not the caller is signed in. The core still checks
every permission; the BFF only narrows what the console can reach.
