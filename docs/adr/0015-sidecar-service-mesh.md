# 15. Istio sidecars for mTLS and workload identity

## Status

Accepted

## Context

PCI DSS 4.2.1 and the HIPAA transmission security rule ask for strong cryptography on every
transmission of protected data, including calls inside the cluster. The token vault decides who may
tokenize, forward and manage by the caller's identity, which must come from something the caller
cannot forge. Services are written in five languages, so terminating mTLS in each of them means five
certificate stacks and five rotation paths.

## Decision

- Istio in sidecar mode with the CNI plugin and native sidecar containers. A mesh-wide
  PeerAuthentication is STRICT, so a workload accepts only mTLS.
- Identity is the Kubernetes service account, carried as the SPIFFE ID in the workload
  certificate that istiod issues and rotates.
- Each service's AuthorizationPolicy is rendered from the same `ingressFrom` list as its
  NetworkPolicy, so network rules and identity rules name the same callers. A namespace
  allow-nothing policy covers anything without one.
- The vault reads the caller from `x-forwarded-client-cert`, which the sidecar sets from the
  verified client certificate and replaces on every request. A header the client sends is ignored.
- The sidecar image is copied into this repository's registry and signed by the deploy workflow,
  so the admission policy that admits only signed images by digest covers it unchanged.

## Consequences

No service holds a certificate or a TLS library for in-cluster calls, and rotation is istiod's
job. Every pod carries an extra container and every call an extra hop through two proxies. The
mesh control plane is a dependency of every pod start, so istiod runs with more than one replica.
Ambient mode was not chosen because the vault needs the per-request client identity that a sidecar
supplies without a waypoint proxy.
