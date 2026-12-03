# 12. No blockchain or stablecoin settlement in v1

## Status

Accepted

## Context

Stablecoin settlement is in real use and growing, and the platform could include it. It also brings
money transmission licensing, travel-rule obligations, wallet custody and chain-specific
reconciliation, none of which improve the card, ACH and payout paths.

## Decision

Blockchain and stablecoin settlement are out of scope for v1. The `Rail` enum reserves
`RAIL_CRYPTO_RESERVED` so a later version can add the rail without a breaking change, and the
payout gateway's provider contract is general enough to carry it.

## Consequences

The v1 surface covers cards, wallets (Apple Pay, Google Pay, Amazon Pay, PayPal), ACH and instant
payouts. Revisiting this decision is a product and licensing question first and an engineering
question second.
