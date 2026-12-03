# 15. Istio sidecars for mTLS and workload identity

## Status

Accepted

## Context

PCI DSS 4.2.1 requires strong cryptography for PAN sent over open, public networks. The platform
also encrypts every call inside the cluster, which supports 4.2.1, segmentation under 1.3 and the
HIPAA transmission security standard (164.312(e)(1)). The token vault decides who may tokenize,
forward and manage by the caller's identity, which must come from something the caller cannot
forge. Services are written in five languages, so terminating mTLS in each service means five
certificate stacks and five rotation paths.

## Decision

- Istio runs in sidecar mode with the CNI plugin and native sidecar containers. A mesh-wide
  PeerAuthentication is `STRICT`, so a workload accepts only mTLS.
- Identity is the Kubernetes service account, carried as the SPIFFE ID in the workload certificate
  that istiod issues and rotates.
- Each service's AuthorizationPolicy is rendered from the same `ingressFrom` list as its
  NetworkPolicy, so network rules and identity rules name the same callers. A namespace
  allow-nothing policy covers any service without one.
- The token vault reads the caller from `x-forwarded-client-cert`. The sidecar appends an element
  for the verified client certificate to whatever the client sent, so the token vault accepts only
  a header with exactly one element whose `By` is the token vault's own identity. Anything else is
  anonymous.
- An admission policy refuses pods in `payorch` without the sidecar or with inbound ports excluded
  from it, and the Helm chart refuses a CDE workload outside the mesh.
- The sidecar image is copied by a pinned upstream digest into this repository's registry and
  signed by the deploy workflow, so the admission policy that admits only signed images by digest
  covers it unchanged.
- Ambient mode was not chosen: the token vault needs the per-request client identity that a sidecar
  supplies without a waypoint proxy.

## Consequences

No service holds a certificate or a TLS library for in-cluster calls, and rotation is istiod's job.
Every pod carries an extra container, and every call takes an extra hop through two proxies. The
mesh control plane is a dependency of every pod start, so istiod runs two replicas with a
PodDisruptionBudget.
