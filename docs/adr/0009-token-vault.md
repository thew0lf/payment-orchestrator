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
- Envelope encryption: a fresh AES-256-GCM data key per card, wrapped by a key-encryption key. KMS
  holds the KEK, and one KEK serves the deployment; with KMS, automatic key rotation needs no
  re-wrap. `token-vault rewrap` re-wraps data keys from older local KEK versions, or onto the KMS
  key, without touching card ciphertext. Terraform can provision an optional CloudHSM cluster in
  the PCI subnets.
- **Forward** is preferred to **Detokenize**: the vault itself sends the card to an allow-listed
  processor host on the connector's behalf, so plaintext never returns to the caller.
- Callers are allow-listed per operation; Detokenize is off by default.
- Only the connector gateway can reach the vault: NetworkPolicy, the mesh AuthorizationPolicy and
  security groups for pods each admit only it, and both run on the tainted PCI node pool.
- Records are stored in the vault's own Aurora PostgreSQL in the PCI subnets.

## Consequences

The cardholder data environment is two services and their nodes. Tenants get the scope options
described in PP-05. The platform never claims a
tenant's integration qualifies for SAQ A; that is the tenant's assessor's call.
