# 10. Compliance as code: one control matrix, four frameworks

## Status

Accepted

## Context

PCI DSS v4.0.1, SOC 2, ISO 27001:2022 and HIPAA overlap heavily. Four programs with four evidence
sets cost four times as much and drift apart.

## Decision

- `infra/terraform/controls/matrix.yaml` defines each control once (for example
  `encryption_at_rest`, `network_segmentation`) and maps it to the requirement ids in all four
  frameworks.
- Terraform tags every taggable AWS resource `ctrl:<id>` and labels every GCP resource
  `ctrl-<id with hyphens>` with the value `on`. The Helm chart labels every workload
  `ctrl.payorch.io/<id with hyphens>`. Evidence queries select by control.
- Policy tests fail when a control implemented by Terraform has no tagged resource. Checkov runs
  on Terraform and on rendered Kubernetes manifests, and every skip carries a written reason.
- AWS Config conformance packs for PCI DSS and HIPAA run in the account.
- HIPAA is offered per tenant under a BAA and described as aligned, never certified.

## Consequences

An auditor's question ("show me encryption at rest") becomes a tag query. Adding a resource without
its control tag fails the build. PP-06 is generated from the same matrix, so the document cannot
disagree with the code.
