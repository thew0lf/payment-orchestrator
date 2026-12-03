# 14. Fraud monitoring in four layers: decide, watch, investigate, learn

## Status

Accepted

## Context

A per-payment score catches some fraud and misses patterns that only show across many payments:
card testing, enumeration, refund abuse, payout fraud and merchant accounts drifting toward card
network monitoring thresholds. Tenants also need to see why a payment was declined.

## Decision

- **Decide**: the risk service scores every payment before routing, using rules, real-time
  velocity features and a versioned model, and returns a decision with reasons.
- **Watch**: streaming detectors on the event stream, written in the shared rule shape, emit
  `rule.fired` to alert groups and effects. They start in shadow mode.
- **Investigate**: reviews and alerts become cases in the operator console, worked with the
  assistant (ADR 13). Analysts decide, and their decisions become labels.
- **Learn**: PySpark builds point-in-time training sets from the event archive. New models run as
  challengers in shadow mode, and two people promote them.
- Card data never enters any of these layers. Features use fingerprints and card facts.

## Consequences

Each layer works at its own speed and fails independently. The payment path depends only on the
risk service, which degrades to rules. The cost is a stream processing component and a labeled
data pipeline, both of which also serve reconciliation and reporting.
