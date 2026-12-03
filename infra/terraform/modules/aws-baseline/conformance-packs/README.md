# Vendored AWS Config conformance packs

Copied unchanged from `awslabs/aws-config-rules/aws-config-conformance-packs` (CC0 1.0):

| File | Upstream |
|---|---|
| `pci-dss-v4.yaml` | `Operational-Best-Practices-for-PCI-DSS-v4.0-including-global-resourcetypes.yaml` |
| `hipaa-security.yaml` | `Operational-Best-Practices-for-HIPAA-Security.yaml` |

These are sample packs, not attestations: passing them is evidence for an assessor, not a certificate.

AWS publishes no SOC 2 or ISO 27001 pack. Those frameworks are covered by Security Hub standards (Foundational Security Best Practices, NIST 800-53 Rev. 5, CIS 3.0) and by the control matrix in `infra/terraform/controls/matrix.yaml`.
