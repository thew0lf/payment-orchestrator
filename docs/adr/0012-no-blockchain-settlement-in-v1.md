# 12. No blockchain or stablecoin settlement in v1

## Status

Accepted

## Context

Stablecoin settlement is real and growing, and a showcase could include it. It also brings money
transmission licensing, travel-rule obligations, wallet custody and chain-specific reconciliation,
none of which make the card, ACH and payout paths better.

## Decision

Out of v1. The `Rail` enum reserves `RAIL_CRYPTO_RESERVED` so a later version adds a rail without a
breaking change, and the payout gateway's provider contract is general enough to carry it.

## Consequences

The v1 surface stays focused on cards, wallets (Apple Pay, Google Pay, Amazon Pay, PayPal), ACH and
instant payouts. Revisiting this is a product and licensing decision first, an engineering one second.
