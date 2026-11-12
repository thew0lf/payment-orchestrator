# 9. A Rust token vault with envelope encryption; Forward over Detokenize

## Status

Accepted

## Context

Holding card numbers puts the platform in PCI DSS scope as a service provider. The smallest
defensible scope is one service that stores card data encrypted and one service that is allowed to
ask it to reach a processor.

## Decision

- The vault is written in Rust: no garbage collector holding copies of secrets, and explicit
  zeroization of plaintext buffers.
- Envelope encryption: a fresh AES-256-GCM data key per card, wrapped by a versioned key-encryption
  key. Rotation re-wraps data keys without touching card data. KMS holds the KEK; an HSM-backed key
  is an option for tenants who require it.
- **Forward** is preferred to **Detokenize**: the vault itself sends the card to an allow-listed
  processor host on the connector's behalf, so plaintext never returns to the caller.
- Callers are allow-listed per operation; Detokenize is off by default.
- Only the connector gateway can reach the vault (NetworkPolicy now; security groups for pods and
  mesh identities next, backlog G8 and G9), and both run on a tainted node pool.

## Consequences

The cardholder data environment is two services and their nodes. Tenants get three scope options
(hosted fields, their own vault, network tokens) described in PP-05. The platform never claims a
tenant's integration qualifies for SAQ A; that is the tenant's assessor's call.
