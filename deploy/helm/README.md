# Helm chart

One chart, `service/`, deploys every service; each service is a values file in `values/`.
The chart's defaults are strict, and a values file loosens only what it needs.

## Pod defaults

- Non-root (uid 65532), read-only root filesystem, every capability dropped, RuntimeDefault
  seccomp, no service account token, no service links.
- Images deploy by digest. Probes are native gRPC where the service speaks gRPC.
- PodDisruptionBudget, CPU autoscaling, zone spread and a preStop delay for clean rollouts.
- Labels `ctrl.payorch.io/<control id with _ replaced by ->` tie each workload to
  `infra/terraform/controls/matrix.yaml`, the same control ids the Terraform tags use.

## Zones

- `zone: cde` schedules on the tainted PCI node pool (`infra/terraform/modules/aws-eks`); every
  other zone schedules on the general pool. The zone is a label, so evidence queries and
  NetworkPolicy selectors can use it.
- `zone: cde` also requires `securityGroupIds`. The chart renders a SecurityGroupPolicy, so the
  token vault and connector gateway pods get their own network interface with the `aws-pci-zone`
  security groups (`vault_security_group_id`, `connector_security_group_id`). The VPC CNI runs in
  standard mode, so a pod's traffic must pass both those groups and NetworkPolicy. Only the
  connector gateway reaches the token vault on 50061, only the app tier reaches the connector
  gateway on 50063, and the token vault's Aurora admits only the token vault's security group.

## Network policy

NetworkPolicy denies everything; the values file lists each allowed caller and destination. That
list is the data-flow diagram PCI DSS 1.2.3 and 1.2.4 ask for, kept in code. Internet egress
defaults to port 443 (`egressInternetPorts`; the payments core also opens 7233 to Temporal Cloud)
and still passes the egress firewall's domain allow list.

## Service mesh

`mesh.enabled` (default true) labels the pod for Istio sidecar injection (`deploy/mesh`). The mesh
accepts only mTLS between workloads, and the chart renders an AuthorizationPolicy from
`ingressFrom`: each peer is admitted by the service account in its certificate
(`<trustDomain>/ns/<namespace>/sa/<serviceAccount or app>`) and only on the service's ports.

NetworkPolicy then admits monitoring only on the sidecar's merged metrics port 15020, which serves
the app's metrics named by `metrics` alongside the sidecar's, and lets the sidecar reach istiod on
15012. A `zone: cde` workload with `mesh.enabled: false` does not render, and
`deploy/policy/mesh.yaml` refuses pods in `payorch` without the sidecar or with inbound ports
excluded from it.

## Image signing

On main, the deploy workflow pushes each image to `ghcr.io/thew0lf/payorch-<service>`, signs it
keylessly with Cosign under the workflow's GitHub identity, and attaches a signed SPDX SBOM.

`deploy/policy/verify-images.yaml` is a Kyverno policy that admits pods in `payorch`, and
ephemeral containers added to them, only when every image:

- is from that registry,
- is referenced by digest,
- is signed by that workflow, and
- carries the SBOM attestation.

Every pull request that touches `deploy/`, `services/`, `apps/` or `contracts/` builds each image
and uploads its SBOM; a push to main that touches them publishes and signs.

## Checks

`check.py` enforces the contract without Helm: control ids exist, zones are valid, and every
egress flow is matched by the destination's ingress rule. CI also runs `helm lint --strict`,
`helm template`, kubeconform and Checkov's Kubernetes checks on every service, and `kyverno test`
on the admission policy (`deploy/policy/tests`).

## Install

```sh
helm upgrade --install router deploy/helm/service -f deploy/helm/values/router.yaml \
  --set image.repository=ghcr.io/thew0lf/payorch-router --set image.digest=$DIGEST -n payorch
helm upgrade --install token-vault deploy/helm/service -f deploy/helm/values/token-vault.yaml \
  --set image.repository=ghcr.io/thew0lf/payorch-token-vault --set image.digest=$DIGEST \
  --set "securityGroupIds={$(tofu output -raw vault_security_group_id)}" -n payorch
```

## Secrets

Secrets never appear in the chart or values files. `secretFiles` names Kubernetes Secrets that
External Secrets syncs from AWS Secrets Manager. Each Secret is mounted read-only at
`/run/secrets/<secret>/<KEY>` (mode 0440, group 65532), and at startup each service reads the
`<KEY>` files under `SECRETS_DIR` as settings of the same name (see
[Configuration and security](../../docs/configuration.md#secrets)). A variable set in the
environment takes precedence over a file. A rotated Secret takes effect after a pod restart.

## Mesh installation

`deploy/mesh` installs Istio at the version in `ISTIO_VERSION` from the upstream charts:

```sh
helm upgrade --install istio-base base -n istio-system --create-namespace --repo https://istio-release.storage.googleapis.com/charts --version "$(cat deploy/mesh/ISTIO_VERSION)"
helm upgrade --install istio-cni cni -n istio-system --repo https://istio-release.storage.googleapis.com/charts --version "$(cat deploy/mesh/ISTIO_VERSION)" -f deploy/mesh/cni.yaml
helm upgrade --install istiod istiod -n istio-system --repo https://istio-release.storage.googleapis.com/charts --version "$(cat deploy/mesh/ISTIO_VERSION)" -f deploy/mesh/istiod.yaml --set global.proxy.image=ghcr.io/thew0lf/payorch-istio-proxyv2@sha256:<digest>
kubectl apply -f deploy/mesh/policy.yaml
```

`ISTIO_PROXY_DIGEST` pins the upstream `istio/proxyv2` image; CI fails if the version's tag no
longer resolves to it. On main the deploy workflow's `mesh-proxy` job copies that digest into
`ghcr.io/thew0lf/payorch-istio-proxyv2`, signs it, attaches its SBOM and writes the reference to
its summary, which is the `global.proxy.image` value above.

`deploy/mesh/ingress-nginx.yaml` puts the ingress controller in the mesh as the `ingress-nginx`
service account that the public services' policies name. The chart renders no Ingress; an Ingress
to a service in the mesh carries `nginx.ingress.kubernetes.io/upstream-vhost:
<service>.payorch.svc.cluster.local`, which lets the controller's sidecar match the request to that
service and send it over mTLS.
