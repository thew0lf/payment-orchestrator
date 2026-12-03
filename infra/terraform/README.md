# Infrastructure as code

Terraform (OpenTofu compatible) for the reference deployment. AWS hosts money movement; GCP is a live second edge. Compliance is encoded in the code, not described beside it.

## Layout

```
controls/matrix.yaml     one control set mapped to PCI DSS v4.0.1, SOC 2, ISO 27001:2022, HIPAA
modules/
  controls/              reads the matrix, returns ctrl:<id> tags (AWS) and ctrl-<id> labels (GCP)
  aws-kms/               one customer-managed key per data class: ledger, pci, logs, phi, data
  aws-baseline/          CloudTrail (multi-region, validated, Object Lock archive), AWS Config with the
                         PCI DSS 4.0 and HIPAA Security conformance packs, Security Hub (Foundational,
                         PCI DSS 4.0.1, CIS 3.0, NIST 800-53 r5), GuardDuty, Inspector, Macie, Access
                         Analyzer, password policy, EBS and S3 account guardrails, alert routing
  aws-network/           3 AZs x 5 tiers; PCI subnets egress only through Network Firewall to an
                         allow list of processor domains; flow logs; private endpoints; PCI NACL
  aws-eks/               private API, KMS secrets, all control plane logs, access entries, Bottlerocket,
                         IMDSv2, tainted PCI node group
  aws-data/              Aurora PostgreSQL (pgaudit, TLS only, IAM auth, PITR 35 days), Valkey (TLS, AUTH,
                         KMS), MSK (TLS, IAM, KMS), evidence bucket, weekly Macie scan
  aws-pci-zone/          security groups for pods: the vault (gRPC from the connector gateway only) and the
                         connector gateway (gRPC from the payments core and webhook ingester only); the
                         vault's Aurora, KMS KEK and Pod Identity role; processor secrets under the PCI key;
                         optional CloudHSM
  aws-bedrock/           guardrail for the assistant, model invocation logging, and a pod role limited to the
                         listed models
  aws-data-jobs/         event lake bucket and the EMR Serverless application for services/data-jobs
  aws-logging/           service and audit log groups for Fluent Bit, the risk drift alarm, and Security Lake
                         for the SIEM
  aws-edge/              WAF with managed rule groups, rate limiting and redacted logging
  aws-backup/            vault locked in compliance mode, daily and weekly plans, cross-region copies
  gcp-edge/              private GKE Autopilot (CMEK, Binary Authorization, Google Groups RBAC), Cloud Armor,
                         data access audit logs, locked CMEK log bucket, org policy guardrails, deny-all firewall
envs/
  aws-prod/              wires the AWS modules (primary us-east-1, DR us-west-2)
  gcp-edge/              wires the GCP edge
tests/test_controls.py   policy tests: every resource declares its controls, every control is implemented
```

## How the controls work

Every resource names the controls it implements:

```hcl
tags = merge(var.tags, var.ctrl.audit_logging, var.ctrl.log_integrity)
```

which becomes, on the resource in AWS:

```
ctrl:audit_logging = pci 10.2.1 10.2.2 / soc2 CC7.2 / iso A.8.15 / hipaa 164.312.b
ctrl:log_integrity = pci 10.3.2 10.3.3 / soc2 CC7.2 / iso A.8.15 / hipaa 164.312.c.1
```

An assessor can answer "show me everything that implements PCI 10.3.2" with one tag query, and the answer comes from the same file that generates PP-06.

The policy tests fail the build when:

- a taggable resource declares no control,
- a resource names a control that is not in the matrix, or
- a control marked `terraform` has no implementing resource.

Checkov runs on every change. Each skipped check carries its reason inside the resource (`#checkov:skip=ID:reason`), so exceptions are reviewed like code.

A mapping says a control supports a requirement. It is not a claim of compliance; that decision belongs to a QSA, a SOC 2 auditor, an ISO certification body or a HIPAA risk analysis. The AWS conformance packs are AWS's samples, vendored unchanged under CC0 (see [`conformance-packs`](modules/aws-baseline/conformance-packs/README.md)).

## Running

```sh
cd infra/terraform/envs/aws-prod
cp terraform.tfvars.example terraform.tfvars   # processor domains, admins, alert emails
tofu init -backend-config="bucket=<state-bucket>" -backend-config="region=us-east-1"
tofu plan
```

### CI checks

These run in CI (`.github/workflows/infra.yml`):

```sh
tofu fmt -check -recursive infra/terraform
tofu -chdir=infra/terraform/envs/aws-prod init -backend=false && tofu -chdir=infra/terraform/envs/aws-prod validate
tofu -chdir=infra/terraform/envs/gcp-edge init -backend=false && tofu -chdir=infra/terraform/envs/gcp-edge validate
checkov -d infra/terraform/modules --framework terraform
python3 -m pytest infra/terraform/tests
```
