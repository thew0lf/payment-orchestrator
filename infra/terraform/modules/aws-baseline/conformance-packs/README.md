# Vendored AWS Config conformance packs

Copied unchanged from `awslabs/aws-config-rules/aws-config-conformance-packs` (CC0 1.0):

| File | Upstream |
|---|---|
| `pci-dss-v4.yaml` | `Operational-Best-Practices-for-PCI-DSS-v4.0-including-global-resourcetypes.yaml` |
| `hipaa-security.yaml` | `Operational-Best-Practices-for-HIPAA-Security.yaml` |

They are sample packs, not attestations: passing them is evidence for an assessor, not a certificate. AWS publishes no SOC 2 or ISO 27001 pack; those frameworks are covered by Security Hub standards (Foundational Security Best Practices, NIST 800-53 rev 5, CIS) and the control matrix in `infra/terraform/controls/matrix.yaml`.
